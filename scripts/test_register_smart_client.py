#!/usr/bin/env python3
"""Tests for scripts/register_smart_client.py: the scope to permission mapping,
and what a dry run and a real run look up, send and print.

Run: python scripts/test_register_smart_client.py

Needs `requests` (scripts/requirements.txt), which the script imports; no
network access and no Smile CDR server are used.
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))

import register_smart_client as r  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
READ = {"FHIR_ALL_READ"}
WRITE = {"FHIR_ALL_WRITE", "FHIR_TRANSACTION", "FHIR_ALL_DELETE"}


def grants(scopes: list[str]) -> set[str]:
    """The data-access permissions the scopes map to, without the base ones
    every backend client gets."""
    base = {"ROLE_FHIR_CLIENT", "FHIR_CAPABILITIES", "FHIR_ACCESS_PARTITION_NAME"}
    return {a["permission"] for a in r.scopes_to_authorities(scopes)} - base


class ScopeAccessTests(unittest.TestCase):
    def assertAccess(self, scope: str, read: bool, write: bool) -> None:
        self.assertEqual(r.system_scope_access(scope), (read, write), scope)

    def test_v1_modes(self):
        self.assertAccess("system/*.read", True, False)
        self.assertAccess("system/Patient.read", True, False)
        self.assertAccess("system/*.write", False, True)
        self.assertAccess("system/Observation.write", False, True)
        self.assertAccess("system/*.*", True, True)
        self.assertAccess("system/Patient.*", True, True)

    def test_v2_read_letters(self):
        self.assertAccess("system/*.r", True, False)
        self.assertAccess("system/*.rs", True, False)
        self.assertAccess("system/Patient.s", True, False)

    def test_v2_write_letters(self):
        self.assertAccess("system/*.c", False, True)
        self.assertAccess("system/*.u", False, True)
        self.assertAccess("system/*.d", False, True)
        self.assertAccess("system/Patient.cud", False, True)

    def test_v2_read_and_write_letters(self):
        self.assertAccess("system/*.cruds", True, True)
        self.assertAccess("system/Observation.crs", True, True)
        self.assertAccess("system/Encounter.rus", True, True)

    def test_mode_comes_from_before_the_query(self):
        self.assertAccess("system/Observation.rs?category=http://loinc.org|1234-5", True, False)
        self.assertAccess("system/Observation.rs?code=x.write", True, False)
        self.assertAccess("system/Observation.rs?code=a.*", True, False)
        self.assertAccess("system/Observation.c?category=vital-signs", False, True)

    def test_unrecognised_modes_grant_nothing(self):
        for scope in ("system/*.", "system/*", "system/*.rc", "system/*.sr", "system/*.x",
                      "system/*.readwrite", "system/Patient.ss", "system/*.READ"):
            with self.subTest(scope=scope):
                self.assertEqual(r.system_scope_access(scope), (False, False))

    def test_non_system_scopes_grant_nothing(self):
        for scope in ("patient/*.read", "user/*.cruds", "patient/*.*", "launch", "openid",
                      "not_a_smart_scope", "Xsystem/*.read"):
            with self.subTest(scope=scope):
                self.assertEqual(r.system_scope_access(scope), (False, False))


class AuthoritiesTests(unittest.TestCase):
    def test_read_only_scopes(self):
        self.assertEqual(grants(["system/*.read"]), READ)
        self.assertEqual(grants(["system/Patient.s"]), READ)
        self.assertEqual(grants(["system/*.rs"]), READ)
        self.assertEqual(grants(["system/Observation.rs?code=x.write"]), READ)

    def test_write_only_scopes(self):
        self.assertEqual(grants(["system/*.write"]), WRITE)
        self.assertEqual(grants(["system/*.u"]), WRITE)
        self.assertEqual(grants(["system/Patient.cud"]), WRITE)

    def test_read_and_write_scopes(self):
        self.assertEqual(grants(["system/*.*"]), READ | WRITE)
        self.assertEqual(grants(["system/*.cruds"]), READ | WRITE)
        self.assertEqual(grants(["system/*.read", "system/Patient.c"]), READ | WRITE)

    def test_no_data_scopes(self):
        self.assertEqual(grants([]), set())
        self.assertEqual(grants(["openid", "patient/*.read"]), set())

    def test_partition_grant_names_the_tenant(self):
        auths = r.scopes_to_authorities(["system/*.read"], tenant="VENDOR-X")
        self.assertIn({"permission": "FHIR_ACCESS_PARTITION_NAME", "argument": "VENDOR-X"}, auths)

    def test_committed_clients_keep_their_grants(self):
        """The backend clients registered from smile/module-config map as before."""
        expected = {"system/*.read": READ, "system/*.*": READ | WRITE}
        for path in sorted((ROOT / "smile" / "module-config").glob("*-clients.json")):
            for client in json.loads(path.read_text()).get("clients", []):
                for scope in client.get("scopes", []):
                    if scope in expected:
                        self.assertEqual(grants([scope]), expected[scope], f"{path.name} {scope}")


class DefaultWriteRefusalTests(unittest.TestCase):
    def test_write_on_default_refused(self):
        for scopes in (["system/*.*"], ["system/*.write"], ["system/*.cruds"], ["system/*.u"],
                       ["system/Patient.cud"], ["system/*.read", "system/Patient.d"]):
            with self.subTest(scopes=scopes):
                self.assertIsNotNone(r.default_write_refusal("backend-service", scopes, "DEFAULT"))

    def test_read_on_default_allowed(self):
        for scopes in (["system/*.read"], ["system/Patient.s"], ["system/*.rs"],
                       ["system/Observation.rs?code=x.write"]):
            with self.subTest(scopes=scopes):
                self.assertIsNone(r.default_write_refusal("backend-service", scopes, "DEFAULT"))

    def test_write_in_own_tenant_allowed(self):
        self.assertIsNone(r.default_write_refusal("backend-service", ["system/*.cruds"], "VENDOR-X"))

    def test_default_in_a_tenant_list_refused(self):
        self.assertIsNotNone(r.default_write_refusal("backend-service", ["system/*.u"], "VENDOR-X,default"))

    def test_app_launch_clients_not_checked(self):
        self.assertIsNone(r.default_write_refusal("smart-app-launch", ["system/*.*"], "DEFAULT"))


PASSWORD = "s3cret-password"
AUTH = base64.b64encode(f"admin:{PASSWORD}".encode()).decode()
CLIENTS = "/aucore/admin-json/openid-connect-clients/aucore/smart_auth"


class AdminApi:
    """A fake admin JSON API at the transport, below every way of sending a
    request. It answers 401 to a client request with any other credential."""

    def __init__(self, clients=(), auth=AUTH):
        self.clients = {c["clientId"]: c for c in clients}
        self.auth = auth
        self.sent = []
        self.answer = None  # (status, body) for every client request
        self.refuse_from = None  # the client id whose lookup is the first answered 401
        self.location = None  # where a 302 answer points

    def send(self, _adapter, request, **_kwargs):
        self.sent.append(request)
        path = r.urlparse(request.url).path
        status, body = 200, {}
        if path.startswith(CLIENTS):
            client_id = path[len(CLIENTS):].strip("/")
            if self.answer == "no answer":
                raise requests.ConnectionError("connection reset")
            if client_id and client_id == self.refuse_from:
                self.auth = "revoked"
            if self.answer:
                status, body = self.answer
            elif request.headers.get("Authorization") != f"Basic {self.auth}":
                status = 401
            elif request.method == "GET":
                status, body = (200, self.clients[client_id]) if client_id in self.clients else (404, {})
            else:
                body = json.loads(request.body)
                self.clients[body["clientId"]] = body
        response = requests.Response()
        response.status_code = status
        response.url, response.request = request.url, request
        if self.location and status == 302:
            response.headers["Location"] = self.location
        response._content_consumed = True
        response._content = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        return response

    def methods(self):
        return [q.method for q in self.sent]

    def lookups(self):
        return [q for q in self.sent if CLIENTS in q.url and q.method == "GET"]


APP = {"clientId": "app", "clientName": "App", "clientType": "smart-app-launch",
       "scopes": ["openid"], "redirectUris": ["https://app.example.com/cb"]}
BACKEND = {"clientId": "backend", "clientName": "Backend", "clientType": "backend-service",
           "scopes": ["system/*.read"]}
# As the admin API answers a read: the secret is masked.
STORED_BACKEND = {"clientId": "backend", "clientName": "Backend", "pid": 7, "scopes": ["system/*.read"],
                  "allowedGrantTypes": ["CLIENT_CREDENTIALS"], "clientSecrets": [{"secret": "***"}]}
STORED_APP = {"clientId": "app", "clientName": "App", "pid": 8, "scopes": ["openid"],
              "allowedGrantTypes": ["AUTHORIZATION_CODE"]}


class RunTests(unittest.TestCase):
    def go(self, api, clients, *flags):
        """Run the bulk command line; return (exit status, output, summary)."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "clients.json"
            path.write_text(json.dumps({"clients": clients}))
            summary = Path(tmp) / "summary.json"
            secrets = Path(tmp) / "secrets.txt"
            argv = ["register_smart_client.py", "--bulk", "--clients-file", str(path),
                    "--summary-file", str(summary), "--secret-file", str(secrets), *flags]
            out = io.StringIO()
            status = 0
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith(("SMILECDR_", "GITHUB_", "SMART_"))} | {"CSIRO_FHIR_AUTH_64": AUTH}
            with mock.patch.object(requests.adapters.HTTPAdapter, "send",
                                   lambda adapter, request, **kw: api.send(adapter, request, **kw)), \
                    mock.patch.dict(os.environ, env, clear=True), mock.patch("sys.argv", argv), \
                    contextlib.redirect_stdout(out):
                try:
                    r.main()
                except SystemExit as e:
                    status = e.code or 0
                finally:
                    self.data = data = json.loads(summary.read_text()) if summary.exists() else None
                    self.secrets = secrets.read_text() if secrets.exists() else ""
        self.assertNotIn(AUTH, out.getvalue())
        self.assertNotIn(PASSWORD, out.getvalue())
        return status, out.getvalue(), data

    def test_a_dry_run_signs_in_and_says_what_is_there(self):
        api = AdminApi([STORED_APP])
        status, out, data = self.go(api, [APP, BACKEND], "--dry-run")
        self.assertEqual(status, 0, out)
        self.assertIn("| `app` | smart-app-launch | `DEFAULT` | Would skip (exists) |", out)
        self.assertIn("| `backend` | backend-service | `DEFAULT` | Would register |", out)
        self.assertEqual((data["succeeded"], data["skipped"], data["failed"]), (1, 1, 0))
        self.assertEqual([q.url.rsplit("/", 1)[1] for q in api.lookups()], ["app", "backend"])
        for q in api.lookups():
            self.assertEqual(q.headers["Authorization"], f"Basic {AUTH}")

    def test_a_dry_run_sends_only_get_requests(self):
        for flags in ([], ["--update-existing"], ["--update-existing", "--client-secret", "new-secret"],
                      ["--no-skip-existing"]):
            for stored in ([], [STORED_APP, STORED_BACKEND]):
                with self.subTest(flags=flags, stored=len(stored)):
                    api = AdminApi(stored)
                    self.go(api, [APP, BACKEND], "--dry-run", *flags)
                    self.assertEqual(set(api.methods()), {"GET"})

    def test_a_dry_run_session_refuses_every_other_method(self):
        api = AdminApi()
        registrar = r.SmartClientRegistrar("https://smile.example", AUTH, dry_run=True)
        with mock.patch.object(requests.adapters.HTTPAdapter, "send", api.send):
            for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
                with self.subTest(method), self.assertRaisesRegex(RuntimeError, f"must not send {method}"):
                    registrar.session.request(method, "https://smile.example/x")
        self.assertEqual(api.sent, [])

    def test_refused_sign_in_stops_the_run_before_any_write(self):
        for status_code in (401, 403):
            for flags in (["--dry-run"], []):
                with self.subTest(status=status_code, flags=flags):
                    api = AdminApi()
                    api.answer = (status_code, f"no access for {AUTH}")
                    status, out, data = self.go(api, [APP, BACKEND], *flags)
                    self.assertEqual((status, data["succeeded"], data["failed"]), (1, 0, 2))
                    self.assertIn(f"Sign-in refused: the admin JSON API refused the credential (HTTP {status_code}", out)
                    self.assertEqual((set(api.methods()), len(api.lookups())), ({"GET"}, 1))

    def test_a_sign_in_refused_part_way_keeps_the_secrets_already_generated(self):
        api = AdminApi()
        api.refuse_from = "app"
        later = {**BACKEND, "clientId": "later"}
        status, out, data = self.go(api, [BACKEND, APP, later])
        self.assertEqual(status, 1)
        self.assertIn("Sign-in refused: ", out)
        secret = api.clients["backend"]["clientSecrets"][0]["secret"]
        self.assertEqual(self.secrets, f"backend: {secret}\n")
        self.assertNotIn(secret, out)
        self.assertEqual([(x["client_id"], x["success"]) for x in data["results"]],
                         [("backend", True), ("app", False), ("later", False)])
        self.assertEqual((data["succeeded"], data["failed"]), (1, 2))
        self.assertEqual([q.url.rsplit("/", 1)[1] for q in api.lookups()], ["backend", "app"])
        self.assertEqual(api.methods().count("POST"), 1)

    def test_a_refused_write_stops_the_run(self):
        later = {**APP, "clientId": "later"}
        for stored, flags, method in (([], [], "POST"), ([STORED_APP], ["--update-existing"], "PUT")):
            for status_code in (401, 403):
                with self.subTest(method=method, status=status_code):
                    api = AdminApi(stored)
                    send = api.send

                    def refuse(adapter, request, send=send, method=method, code=status_code, **kw):
                        is_app = request.method == method and json.loads(request.body)["clientId"] == "app"
                        response = send(adapter, request, **kw)
                        if is_app:
                            response.status_code = code
                        return response
                    api.send = refuse
                    status, out, data = self.go(api, [BACKEND, APP, later], *flags)
                    self.assertEqual(status, 1, out)
                    self.assertIn(f"Sign-in refused: the admin JSON API refused the credential (HTTP {status_code}", out)
                    self.assertEqual([q.url.rsplit("/", 1)[1] for q in api.lookups()], ["backend", "app"])
                    self.assertEqual((data["succeeded"], data["failed"]), (1, 2))
                    secret = api.clients["backend"]["clientSecrets"][0]["secret"]
                    self.assertEqual(self.secrets, f"backend: {secret}\n")
                    self.assertNotIn(secret, out)

    def test_a_bad_entry_stops_the_run_before_any_request(self):
        bad = ({"clientName": "No id"}, {**APP, "clientId": " "}, "text", {**APP, "clientType": "other"},
               {**APP, "clientName": None}, {**APP, "scopes": "openid"}, {**APP, "scopes": None},
               {**APP, "redirectUris": [1]}, {**APP, "tenant": ["X"]})
        for entry in bad:
            with self.subTest(entry=entry):
                api = AdminApi()
                status, out, _ = self.go(api, [BACKEND, entry])
                self.assertEqual((status, api.sent), (1, []), out)
                self.assertIn("entry 2", out)

    def test_an_odd_stored_definition_keeps_the_secrets_already_generated(self):
        odd = ({"permissions": ["odd-value"]}, {"clientSecrets": ["odd-value"]}, {"allowedGrantTypes": None})
        for fields in odd:
            with self.subTest(fields=fields):
                api = AdminApi([{**STORED_APP, **fields}])
                later = {**BACKEND, "clientId": "later"}
                status, out, data = self.go(api, [BACKEND, APP, later], "--update-existing")
                self.assertEqual(status, 1, out)
                self.assertEqual([x["success"] for x in data["results"]], [True, False, True])
                made = {c: api.clients[c]["clientSecrets"][0]["secret"] for c in ("backend", "later")}
                self.assertEqual(self.secrets, "".join(f"{c}: {s}\n" for c, s in made.items()))
                for text in (*made.values(), "odd-value"):
                    self.assertNotIn(text, out)

    def test_an_interrupted_run_keeps_the_secrets_already_generated(self):
        api = AdminApi()
        send = api.send

        def interrupt(adapter, request, **kw):
            if request.url.endswith("/app"):
                raise KeyboardInterrupt
            return send(adapter, request, **kw)
        api.send = interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.go(api, [BACKEND, APP])
        secret = api.clients["backend"]["clientSecrets"][0]["secret"]
        self.assertEqual(self.secrets, f"backend: {secret}\n")
        self.assertEqual((self.data["succeeded"], self.data["failed"]), (1, 1))

    def test_an_existing_client_is_never_registered_over(self):
        for flags in ([], ["--no-skip-existing"]):
            with self.subTest(flags=flags):
                api = AdminApi([STORED_APP])
                status, out, data = self.go(api, [APP], *flags)
                self.assertEqual(set(api.methods()), {"GET"}, out)
                self.assertEqual((status, data["failed"]), (1, 1) if flags else (0, 0))

    def test_a_lookup_redirect_is_not_followed(self):
        for target in ("login", f"{CLIENTS}/nobody"):
            with self.subTest(target):
                api = AdminApi()
                api.answer, api.location = (302, ""), "https://smile.sparked-fhir.com/" + target.lstrip("/")
                status, out, data = self.go(api, [APP])
                self.assertEqual((status, data["failed"], len(api.lookups()), set(api.methods())), (1, 1, 1, {"GET"}), out)
                self.assertFalse([q for q in api.sent if q.url == api.location])

    def test_a_redirected_write_is_a_failure(self):
        for stored, flags, method in (([], [], "POST"), ([STORED_APP], ["--update-existing"], "PUT")):
            with self.subTest(method):
                api = AdminApi(stored)
                send = api.send

                def redirect(adapter, request, send=send, method=method, **kw):
                    response = send(adapter, request, **kw)
                    if request.method == method:
                        response.status_code = 302
                        response.headers["Location"] = "https://smile.sparked-fhir.com/login"
                    return response
                api.send = redirect
                status, out, data = self.go(api, [APP], *flags)
                self.assertEqual((status, data["failed"], api.methods()[-1]), (1, 1, method), out)

    def test_a_failed_lookup_is_not_read_as_no_such_client(self):
        for answer in ("no answer", (302, ""), (400, "bad"), (200, "<html>sign in</html>")):
            for flags in (["--dry-run"], []):
                with self.subTest(answer=answer, flags=flags):
                    api = AdminApi()
                    api.answer = answer
                    status, out, data = self.go(api, [APP], *flags)
                    self.assertEqual((status, data["failed"], set(api.methods())), (1, 1, {"GET"}), out)

    def test_a_dry_run_predicts_the_real_run(self):
        cases = {
            "new": ([], []), "exists": ([STORED_APP, STORED_BACKEND], []),
            "exists, not skipping": ([STORED_APP], ["--no-skip-existing"]),
            "update": ([STORED_APP], ["--update-existing"]),
            "update, masked secret": ([STORED_BACKEND], ["--update-existing"]),
            "update, new secret": ([STORED_BACKEND], ["--update-existing", "--client-secret", "new-secret"]),
        }
        keys = ("client_id", "success", "already_exists", "updated", "error_message")
        for name, (stored, flags) in cases.items():
            with self.subTest(name):
                runs = []
                for dry in (["--dry-run"], []):
                    api = AdminApi(json.loads(json.dumps(stored)))
                    status, out, data = self.go(api, [APP, BACKEND], *flags, *dry)
                    self.assertNotIn("new-secret", out)
                    runs.append((status, [[x[k] for k in keys] for x in data["results"]]))
                self.assertEqual(*runs)

    def test_a_secret_the_server_echoes_is_not_printed(self):
        api = AdminApi()
        send = api.send

        def echo(adapter, request, **kw):
            response = send(adapter, request, **kw)
            if request.method == "POST":
                response.status_code = 400
                response._content = b"rejected: " + request.body
            return response
        api.send = echo
        status, out, _ = self.go(api, [BACKEND])
        secret = json.loads(api.sent[-1].body)["clientSecrets"][0]["secret"]
        self.assertEqual(status, 1)
        self.assertIn("***REDACTED***", out)
        self.assertNotIn(secret, out)


if __name__ == "__main__":
    unittest.main()
