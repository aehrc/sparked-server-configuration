#!/usr/bin/env python3
"""
SmileCDR Package Synchronization Script

This script synchronizes FHIR IG packages across SmileCDR nodes.

It installs the desired versions a node does not store. It removes only the
versions --remove-versions names, one by one. It refuses the whole run when
one of them is a version the package source or the node's seed
(simplified-multinode.yaml) wants, or one a wanted package declares as a
dependency: a stored version nobody lists is often a dependency the server
fetched, not a leftover. Every decision is made
once, before any change, from the full list of stored versions the registry
gives per package id, and printed as a plan (install, uninstall, keep). A dry
run prints that plan and stops; a real run prints the same plan and carries
it out. Both exit 1 when a lookup the plan needs failed.

Usage:
    # From GitHub Actions workflow
    python sync_packages.py --base-url https://smile.sparked-fhir.com --nodes aucore --source config --dry-run

    # Or sync all nodes from config
    python sync_packages.py --base-url https://smile.sparked-fhir.com --nodes all --source config

    # Or use custom packages
    python sync_packages.py --base-url https://smile.sparked-fhir.com --nodes aucore --source custom --packages '[{"name":"hl7.fhir.au.base","version":"6.0.0-ballot","installMode":"STORE_ONLY","fetchDependencies":true}]'

Environment Variables:
    SMILECDR_BASE_URL: Base URL for SmileCDR instance
    SMILECDR_AUTH_BASIC: Base64 encoded basic auth credentials
"""

import argparse
import json
import os
import re
import sys
import tarfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, AbstractSet, Callable, List, Dict, Optional, Tuple

try:
    import requests
except ImportError:
    print("Error: 'requests' library is required. Install with: pip install requests")
    sys.exit(1)

try:
    import yaml
except ImportError:
    print("Error: 'pyyaml' library is required. Install with: pip install pyyaml")
    sys.exit(1)


def package_key(package: Dict) -> str:
    return f"{package['name']}@{package['version']}"


def fold(key: str) -> str:
    """An id@version for deciding what is protected, where letter case must not
    matter: a stored 1.1.0-DRAFT is the seed's 1.1.0-draft."""
    return key.casefold()


REMOVAL = re.compile(r"([a-z0-9][a-z0-9._-]*)@([0-9A-Za-z][0-9A-Za-z.+-]*)")
EXACT_VERSION = re.compile(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]+)?")
FHIR_REGISTRY = "https://packages.fhir.org"


def parse_removals(text: str) -> List[Tuple[str, str]]:
    """The (id, version) pairs of a space or comma separated id@version list."""
    out = []
    for item in dict.fromkeys(i for i in re.split(r"[\s,]+", text) if i):
        match = REMOVAL.fullmatch(item)
        if not match:
            raise ValueError(f"not an id@version: {item}")
        out.append((match[1], match[2]))
    return out


def read_manifest(stream: IO[bytes]) -> Dict:
    """package/package.json of a package read as a .tgz stream."""
    with tarfile.open(fileobj=stream, mode='r|gz') as tar:
        for member in tar:
            if member.name == 'package/package.json' and member.isfile():
                return json.load(tar.extractfile(member))
    raise ValueError("it has no package/package.json")


def declared_dependencies(package: Dict, vendored_dir: Path) -> Dict[str, str]:
    """What a package's own package.json declares, as {id: version}.

    Read from where the server gets the package: its packageUrl, or the FHIR
    package registry. A file: URL is a path on the server, whose committed copy
    is in vendored_dir. Sends no credential, and stops reading at package.json,
    which FHIR packages usually carry first. Raises when it cannot be read.
    """
    url = package.get('packageUrl') or f"{FHIR_REGISTRY}/{package['name']}/{package['version']}"
    if url.startswith('file:'):
        with open(vendored_dir / url.rsplit('/', 1)[1], 'rb') as stream:
            manifest = read_manifest(stream)
    else:
        with requests.get(url, timeout=60, stream=True) as response:
            response.raise_for_status()
            manifest = read_manifest(response.raw)
    if not isinstance(manifest, dict) or (
            fold(f"{manifest.get('name')}@{manifest.get('version')}") != fold(package_key(package))):
        raise ValueError("its package.json is for another package or version")
    dependencies = manifest.get('dependencies') or {}
    if not isinstance(dependencies, dict):
        raise ValueError("its package.json has no usable dependencies")
    return {str(name): str(version) for name, version in dependencies.items()}


def dependency_covers(declared_name: str, declared_version: str, name: str, version: str) -> bool:
    """Whether a declared dependency can be served by name@version.

    The server may swap a package for its .r4 variant, so both ids count. A
    declared version that is not exact (6.1.x, latest) covers every version.
    """
    if fold(name) not in (fold(declared_name), fold(declared_name) + '.r4'):
        return False
    return not EXACT_VERSION.fullmatch(declared_version) or fold(declared_version) == fold(version)


def removal_refusals(removals: List[Tuple[str, str]], wanted: List[Dict],
                     declared: Callable[[Dict], Dict[str, str]]) -> List[str]:
    """Why the removals must not be made; empty when they may.

    wanted is every package the source and the node's seed want. A wanted
    package whose dependencies cannot be read refuses the removals, because
    any of them could be one. Only direct dependencies are read.
    """
    wanted_keys = {fold(package_key(p)) for p in wanted}
    problems = [f"{name}@{version} is wanted by the package source or the node's seed"
                for name, version in removals if fold(f"{name}@{version}") in wanted_keys]
    if problems:
        return problems
    for package in {package_key(p): p for p in wanted}.values():
        try:
            dependencies = declared(package)
        except Exception as e:  # any failure at all refuses the removal
            problems.append(f"the dependencies of {package_key(package)} could not be read ({e}), "
                            "so what it needs is unknown")
            continue
        problems += [f"{name}@{version} is a dependency of {package_key(package)}, which is wanted"
                     for name, version in removals
                     if any(dependency_covers(n, v, name, version) for n, v in dependencies.items())]
    return problems


@dataclass
class Plan:
    """What a run does to one node, decided before it changes anything."""
    install: List[Dict] = field(default_factory=list)
    # Keys in `install` that are already stored (a forced reinstall).
    reinstall: List[str] = field(default_factory=list)
    uninstall: List[Tuple[str, str]] = field(default_factory=list)
    # Named for removal, but not stored.
    absent: List[str] = field(default_factory=list)
    # (id@version, why it stays)
    keep: List[Tuple[str, str]] = field(default_factory=list)
    # Why the plan is incomplete. A run with any of these fails, and removes nothing.
    blocked: List[str] = field(default_factory=list)


class SmileCDRPackageSync:
    """Manages package synchronization for SmileCDR nodes"""

    def __init__(self, base_url: str, auth_header: str, dry_run: bool = True):
        self.base_url = base_url.rstrip('/')
        self.dry_run = dry_run
        self.headers = {
            'Content-Type': 'application/json',
            'Authorization': f'Basic {auth_header}'
        }

    def search_packages(self, node_name: str) -> Tuple[Optional[List[Dict]], Optional[str]]:
        """Read the node's npm search index without printing.

        Returns (packages, note). packages is None when the lookup failed (a
        request error, a body that is not JSON, or JSON that is not the npm
        search shape), so a caller can tell a failure from an empty registry.
        note is None when the response shows the list is complete, otherwise
        it says why the list may be incomplete. The npm search format pages
        with `from` and `size` query parameters rather than links, and whether
        Smile pages this endpoint at all has not been checked, so the script
        does not page; it compares the response's `total` with what came back.
        """
        url = f"{self.base_url}/{node_name}/package/npm/-/v1/search"
        try:
            response = requests.get(url, headers=self.headers, timeout=30, allow_redirects=False)
            response.raise_for_status()
            data = response.json()
        except (requests.exceptions.RequestException, ValueError) as e:
            return None, f"search lookup failed: {e}"

        objects = data.get('objects') if isinstance(data, dict) else None
        if not isinstance(objects, list):
            return None, "search lookup failed: the response has no `objects` list"

        packages = []
        for obj in objects:
            package = obj.get('package') if isinstance(obj, dict) else None
            name = package.get('name') if isinstance(package, dict) else None
            version = package.get('version') if isinstance(package, dict) else None
            if not isinstance(name, str) or not isinstance(version, str):
                return None, "search lookup failed: an entry has no package name and version"
            packages.append({'name': name, 'version': version})

        total = data.get('total')
        if isinstance(total, int) and not isinstance(total, bool):
            if total > len(packages):
                return packages, f"possibly incomplete: the search returned {len(packages)} of {total}"
            return packages, None
        return packages, "possibly incomplete: the search response has no `total` to check against"

    def get_installed_packages(self, node_name: str) -> Tuple[Optional[List[Dict]], Optional[str]]:
        """Get the packages the node's search index lists (None if the lookup failed)"""
        url = f"{self.base_url}/{node_name}/package/npm/-/v1/search"

        print(f"\n📦 Fetching installed packages from {node_name}...")
        print(f"   URL: {url}")

        installed, note = self.search_packages(node_name)
        if installed is None:
            print(f"   ❌ {note}")
            return None, note

        print(f"   Found {len(installed)} installed packages")
        if note:
            print(f"   ⚠️  The list is {note}")
        for pkg in installed:
            print(f"     - {pkg['name']}@{pkg['version']}")

        return installed, note

    def _write(self, method: str, url: str, **kwargs) -> requests.Response:
        """The only way this script changes a server; a dry run cannot use it.

        A redirect is an error: followed, a write would become a GET of another
        page, whose 200 would read as success.
        """
        if self.dry_run:
            raise RuntimeError(f"a dry run must not send {method} {url}")
        response = requests.request(method, url, headers=self.headers, allow_redirects=False, **kwargs)
        response.raise_for_status()
        if response.status_code >= 300:
            raise requests.exceptions.HTTPError(f"HTTP {response.status_code} is not a success", response=response)
        return response

    def _uninstall_url(self, node_name: str, package_name: str, package_version: str) -> str:
        return f"{self.base_url}/{node_name}/package/write/{package_name}/{package_version}"

    def _install_url(self, node_name: str) -> str:
        return f"{self.base_url}/{node_name}/package/write/install/by-spec"

    def uninstall_package(self, node_name: str, package_name: str, package_version: str,
                          protected: AbstractSet[str]) -> bool:
        """Uninstall one version, then read the registry again to confirm it.

        protected holds folded keys (see fold). Refuses a protected version.
        Returns True only when the version is gone and every protected version
        of the package stored before is still there: a
        DELETE can time out at the ingress and still succeed, so the registry
        is the answer, not the response.
        """
        key = f"{package_name}@{package_version}"
        if fold(key) in protected:
            raise ValueError(f"{key} is a wanted version and must not be uninstalled")

        print(f"\n   🗑️  Uninstalling {key}")
        before = self.get_installed_versions(node_name, package_name)
        if before is None:
            print(f"      ❌ The registry lookup for {package_name} failed; not uninstalling")
            return False
        if package_version not in before:
            print("      ✓ No longer stored, nothing to uninstall")
            return True

        try:
            self._write('DELETE', self._uninstall_url(node_name, package_name, package_version), timeout=30)
        except requests.exceptions.RequestException as e:
            print(f"      ⚠️  The uninstall returned an error: {e}")
            text = getattr(getattr(e, 'response', None), 'text', '') or ''
            if text:
                print(f"      Response: {text[:300]}")

        after = self.get_installed_versions(node_name, package_name)
        if after is None:
            print(f"      ❌ The registry lookup for {package_name} failed, so the result is unknown")
            return False
        lost = [v for v in before if v not in after and fold(f"{package_name}@{v}") in protected]
        if lost:
            print(f"      ❌ Wanted versions are no longer stored: {', '.join(lost)}")
            return False
        if package_version in after:
            print(f"      ❌ {key} is still stored")
            return False
        print(f"      ✅ Uninstalled; still stored: {', '.join(after) if after else '(none)'}")
        return True

    def get_installed_versions(self, node_name: str, package_name: str) -> Optional[List[str]]:
        """Return every version of one package id stored on a node, or None if the lookup failed.

        Reads the npm packument rather than the search index. `/-/v1/search`
        reports a single object per package id, so it cannot see a version that
        is stored but not current, whereas SmileCDR keys the registry on
        (package id, version) and holds several versions at once.

        A 404 is read as "no version stored", as the npm registry API defines
        it; that Smile answers an unknown package id with 404 has not been
        checked. Any other error, a body that is not JSON, or JSON whose
        `versions` is not an object returns None, never an empty list, so a
        caller does not mistake a failed lookup for an empty registry.
        """
        url = f"{self.base_url}/{node_name}/package/npm/{package_name}"
        try:
            response = requests.get(url, headers=self.headers, timeout=30, allow_redirects=False)
            if response.status_code == 404:
                return []
            response.raise_for_status()
            data = response.json()
        except (requests.exceptions.RequestException, ValueError):
            return None
        versions = data.get('versions') if isinstance(data, dict) else None
        if not isinstance(versions, dict):
            return None
        return sorted(versions.keys())

    def is_package_installed(self, node_name: str, package_name: str, package_version: str) -> bool:
        """Return True if a specific package@version is registered on a node.

        Used to confirm the real post-install state, since SmileCDR can return a
        500 or time out at the ingress while the install itself succeeds.

        Checks the packument first so a correctly stored non-current version is
        not reported as a failed install; falls back to the search index when
        the packument is unavailable.
        """
        versions = self.get_installed_versions(node_name, package_name)
        if versions:
            print(f"      Registry holds {package_name}: {', '.join(versions)}")
            return package_version in versions

        installed, _ = self.search_packages(node_name)
        return any(pkg['name'] == package_name and pkg['version'] == package_version
                   for pkg in installed or [])

    @staticmethod
    def install_payload(package: Dict) -> Dict:
        """The install specification sent for a package."""
        payload = {
            'name': package['name'],
            'version': package['version'],
            'installMode': package.get('installMode', 'STORE_ONLY'),
            'fetchDependencies': package.get('fetchDependencies', True)
        }
        if package.get('packageUrl'):
            payload['packageUrl'] = package['packageUrl']
        return payload

    def install_package(self, node_name: str, package: Dict, reinstall: bool = False) -> bool:
        """Install a package on a node.

        reinstall: the version is already stored. The install is sent with no
        uninstall first, so the version is never missing. The server then works
        from its stored copy and does not fetch the package again (HAPI FHIR
        8.10.0, JpaPackageCache.installPackage).
        """
        package_name = package['name']
        package_version = package['version']
        print(f"\n   📥 {'Reinstalling' if reinstall else 'Installing'} {package_name}@{package_version}")

        try:
            self._write('PUT', self._install_url(node_name), json=self.install_payload(package), timeout=120)
            print(f"      ✅ Installed successfully")
            return True
        except requests.exceptions.RequestException as e:
            response_text = getattr(getattr(e, 'response', None), 'text', '') or ''
            # SmileCDR may return a 500 when fetchDependencies re-inserts a
            # dependency package that already exists (e.g. duplicate key on
            # hl7.terminology.r4). The target package itself is still installed,
            # so confirm the real state before treating this as a failure. For a
            # reinstall the registry cannot tell: the version was there before.
            if not reinstall and self.is_package_installed(node_name, package_name, package_version):
                print(f"      ⚠️  Install returned an error, but "
                      f"{package_name}@{package_version} is registered on {node_name}; treating as success")
                if response_text:
                    print(f"      (server message: {response_text[:300]})")
                return True
            print(f"      ❌ Error installing: {e}")
            if reinstall:
                print("      The version was stored before, so the registry cannot show whether "
                      "the reinstall took effect")
            if response_text:
                print(f"      Response: {response_text}")
            return False

    def report_drift(self, node_name: str, desired_packages: List[Dict],
                     installed_packages: Optional[List[Dict]], search_note: Optional[str],
                     report_unlisted: bool) -> Dict[str, Optional[List[str]]]:
        """Print how the node's registry differs from the desired packages, both ways.

        Read-only (GET requests only, one packument per desired package id), so
        a dry run prints it too. For each desired package id it lists the
        desired version when the node lacks it (missing) and every other stored
        version (extra). The extras matter after a roll: the seed install adds
        the new version but is not known to remove the superseded one. An extra
        can also be a dependency of a wanted package, so a run removes one only
        when it is named (see removal_refusals). With
        report_unlisted (the whole seed config is the source), package ids
        stored on the node that the source does not list are printed as well;
        Smile fetches some of them as dependencies.

        A failed lookup is never reported as "none": an id whose packument
        lookup failed is named, with what could and could not be checked, and
        the block then does not say "No drift". Returns the stored versions per
        desired package id (None where the packument lookup failed) for the
        plan.
        """
        desired_versions: Dict[str, List[str]] = {}
        for pkg in desired_packages:
            desired_versions.setdefault(pkg['name'], []).append(pkg['version'])

        stored_map: Dict[str, Optional[List[str]]] = {}
        missing = []
        extra = []
        fell_back = []
        unknown = []
        for name, versions in desired_versions.items():
            stored = self.get_installed_versions(node_name, name)
            current = [p['version'] for p in installed_packages or [] if p['name'] == name]
            if stored == [] and current:
                # A 404 for an id the search index lists is not a believable
                # "nothing stored", so treat it as a failed lookup.
                stored = None
            stored_map[name] = stored
            if stored is None:
                if installed_packages is None:
                    unknown.append(name)
                    continue
                # The search index shows only the current version of each
                # package id, so a stored non-current version reads as missing
                # and no extra version is visible.
                fell_back.append(name)
                stored = current
            missing += [f"{name}@{v}" for v in versions if v not in stored]
            extra += [f"{name}@{v}" for v in stored if v not in versions]

        print(f"\n🔎 Drift on {node_name} against the desired packages (before any change):")
        print(f"   Missing (desired version not stored): {', '.join(missing) if missing else 'none'}")
        print(f"   Extra (other version of a desired package still stored): {', '.join(extra) if extra else 'none'}")
        if fell_back:
            print(f"   ⚠️  Packument lookup failed, checked against the search index instead "
                  f"(current version only: Extra is not visible, and a stored non-current version "
                  f"reads as Missing): {', '.join(fell_back)}")
        if unknown:
            print(f"   ⚠️  Packument and search lookups both failed, Missing and Extra unknown: "
                  f"{', '.join(unknown)}")

        unlisted = []
        if report_unlisted:
            label = "   Not in the source (stored, package id not listed):"
            if installed_packages is None:
                print(f"{label} unknown ({search_note})")
            else:
                unlisted = sorted({f"{p['name']}@{p['version']}" for p in installed_packages
                                   if p['name'] not in desired_versions})
                listed = ', '.join(unlisted) if unlisted else 'none'
                print(f"{label} {listed}{f' ({search_note})' if search_note else ''}")

        lookups_failed = bool(fell_back or unknown) or (report_unlisted and installed_packages is None)
        if lookups_failed:
            print("   ⚠️  Drift not fully known: a lookup failed (see above), so this is not a clean result")
        elif not (missing or extra or unlisted):
            if report_unlisted and search_note:
                print("   No drift found, but the list of stored package ids may be incomplete (see above)")
            else:
                print("   No drift")

        return stored_map

    def add_stored_versions(self, node_name: str, names: List[str], installed_packages: List[Dict],
                            stored_map: Dict[str, Optional[List[str]]]) -> None:
        """Look up the package ids stored_map lacks, None where the lookup failed."""
        listed = {p['name'] for p in installed_packages}
        for name in names:
            if name not in stored_map:
                stored = self.get_installed_versions(node_name, name)
                stored_map[name] = None if stored == [] and name in listed else stored

    def not_stored(self, node_name: str, packages: List[Dict]) -> List[str]:
        """Read the registry now and return why any of the packages is not known to be stored."""
        problems = []
        for name in dict.fromkeys(p['name'] for p in packages):
            versions = self.get_installed_versions(node_name, name)
            if versions is None:
                print(f"   {name}: (lookup failed)")
                problems.append(f"the registry lookup for {name} failed")
                continue
            print(f"   {name}: {', '.join(versions) if versions else '(none)'}")
            problems += [f"{key} is not stored" for key in dict.fromkeys(
                package_key(p) for p in packages if p['name'] == name and p['version'] not in versions)]
        return problems

    @staticmethod
    def build_plan(desired_packages: List[Dict], seed_packages: List[Dict],
                   stored_map: Dict[str, Optional[List[str]]], force_reinstall: bool,
                   remove_versions: List[Tuple[str, str]]) -> Plan:
        """Decide what to do from the stored versions of each package id.

        Only a version named in remove_versions is uninstalled, and never a
        wanted one. A package id whose lookup failed gets no change, and then,
        or when a version the seed wants is missing and this run does not
        install it, nothing is removed at all.
        """
        plan = Plan()
        desired_keys = {package_key(p) for p in desired_packages}
        seed_keys = {package_key(p) for p in seed_packages}
        protected = {fold(key) for key in desired_keys | seed_keys}
        named = {f"{name}@{version}" for name, version in remove_versions}
        plan.blocked = [f"the registry lookup for {name} failed, so no change is made for it"
                        for name, versions in stored_map.items() if versions is None]
        if named:
            plan.blocked += [f"{package_key(p)}, which the seed wants, is not stored, so nothing is removed"
                             for p in seed_packages
                             if package_key(p) not in desired_keys and stored_map[p['name']] is not None
                             and p['version'] not in stored_map[p['name']]]

        for package in desired_packages:
            stored = stored_map[package['name']]
            key = package_key(package)
            if stored is None:
                continue
            if package['version'] not in stored:
                plan.install.append(package)
            elif force_reinstall:
                plan.install.append(package)
                plan.reinstall.append(key)
            else:
                plan.keep.append((key, "wanted, already stored"))

        for name, stored in stored_map.items():
            for version in stored or []:
                key = f"{name}@{version}"
                if key in desired_keys:
                    continue
                if key in seed_keys:
                    plan.keep.append((key, "wanted by the seed"))
                elif fold(key) in protected:
                    plan.keep.append((key, "a wanted version in other letter case"))
                elif key not in named:
                    plan.keep.append((key, "not in the source or the seed, and not named for removal; "
                                           "it may be a dependency"))
                elif plan.blocked:
                    plan.keep.append((key, "named for removal, but the plan is incomplete"))
                else:
                    plan.uninstall.append((name, version))
        plan.absent = [f"{name}@{version}" for name, version in remove_versions
                       if stored_map[name] is not None and version not in stored_map[name]]
        return plan

    def print_plan(self, node_name: str, plan: Plan) -> None:
        """Print the plan: the same text in a dry run and in a real run."""
        def section(title: str, lines: List[str]) -> None:
            print(f"   {title} ({len(lines)}):{'' if lines else ' none'}")
            for line in lines:
                print(f"     - {line}")

        installs = []
        for package in plan.install:
            payload = self.install_payload(package)
            line = package_key(package)
            if line in plan.reinstall:
                line += " (already stored: installed again from the stored copy)"
            line += f": {payload['installMode']}"
            if payload['fetchDependencies']:
                line += ", and any dependency versions the server decides to fetch"
            if payload.get('packageUrl'):
                line += f", from {payload['packageUrl']}"
            installs.append(line)

        print(f"\n📝 Plan for {node_name} (in this order, installs before uninstalls):")
        section("Install", installs)
        section("Uninstall", [f"{name}@{version}" for name, version in plan.uninstall])
        section("Keep", [f"{key} ({why})" for key, why in plan.keep])
        if plan.absent:
            section("Named for removal but not stored", plan.absent)
        if plan.uninstall:
            print("   Nothing is uninstalled if an install fails or any wanted version is not stored after the "
                  "installs, and the first failed uninstall stops the rest.")
        for reason in plan.blocked:
            print(f"   ❌ Incomplete: {reason}. The run fails")

    def apply_plan(self, node_name: str, plan: Plan, wanted: List[Dict]) -> List[str]:
        """Carry the plan out and return what failed.

        Before the first uninstall the registry is read again, and every wanted
        version must be stored: an install that answered 200 is not proof.
        """
        failed = list(plan.blocked)
        for package in plan.install:
            key = package_key(package)
            if not self.install_package(node_name, package, reinstall=key in plan.reinstall):
                failed.append(f"install {key}")

        if plan.uninstall and not failed:
            print("\n   🔎 Checking that every wanted version is stored before uninstalling anything:")
            failed += [f"before the uninstalls: {problem}" for problem in self.not_stored(node_name, wanted)]
        if plan.uninstall and failed:
            print("\n   ⚠️  Nothing is uninstalled, because an earlier step failed")
        elif plan.uninstall:
            protected = frozenset(fold(package_key(p)) for p in wanted)
            for name, version in plan.uninstall:
                if not self.uninstall_package(node_name, name, version, protected):
                    failed.append(f"uninstall {name}@{version}")
                    break
        return failed

    def sync_node(self, node_name: str, desired_packages: List[Dict], force_reinstall: bool = False,
                  remove_versions: Optional[List[Tuple[str, str]]] = None, report_unlisted: bool = False,
                  seed_packages: Optional[List[Dict]] = None) -> bool:
        """Sync packages for a single node.

        seed_packages is what the node's seed installs; none of its versions is
        ever uninstalled, whatever the desired packages are. remove_versions
        must have passed removal_refusals.
        """
        print(f"\n{'=' * 80}")
        print(f"Processing node: {node_name}")
        print(f"{'=' * 80}")

        if not desired_packages:
            print(f"⚠️  No packages to install for node {node_name}")
            return True

        desired_packages = list({package_key(p): p for p in desired_packages}.values())
        seed_packages = seed_packages or []
        remove_versions = remove_versions or []
        wanted = [*desired_packages, *seed_packages]

        print(f"\nDesired packages ({len(desired_packages)}):")
        for pkg in desired_packages:
            print(f"  - {package_key(pkg)}")

        # The search index lists one version per package id, so it is used only
        # to notice package ids, never to decide what to install or uninstall.
        installed_packages, search_note = self.get_installed_packages(node_name)

        stored_map = self.report_drift(node_name, desired_packages, installed_packages, search_note,
                                       report_unlisted)

        if installed_packages is None:
            # A packument 404 is only believed when the search index agrees, so
            # without the index "not stored" is not known.
            print(f"\n❌ The search lookup failed, so the installed state of {node_name} is unknown; "
                  f"no change is made on this node and the run fails")
            return False

        if remove_versions:
            names = [p['name'] for p in seed_packages] + [name for name, _ in remove_versions]
            self.add_stored_versions(node_name, names, installed_packages, stored_map)

        plan = self.build_plan(desired_packages, seed_packages, stored_map, force_reinstall, remove_versions)
        self.print_plan(node_name, plan)

        if self.dry_run:
            failed = plan.blocked
        else:
            print(f"\n🔄 Applying the plan...")
            failed = self.apply_plan(node_name, plan, wanted)

            # Read every stored version again: the result is what the registry
            # holds now, not what the requests above answered.
            print(f"\n📋 Registry state after the run:")
            failed += [f"at the end: {problem}" for problem in
                       self.not_stored(node_name, wanted if remove_versions else desired_packages)]
            for problem in failed:
                print(f"   ❌ {problem}")

        print(f"\n{'=' * 80}")
        print(f"Completed processing node: {node_name}")
        print(f"{'=' * 80}")

        return not failed


def load_packages_from_config(config_path: Path) -> Dict[str, List[Dict]]:
    """Load packages from simplified-multinode.yaml"""
    with open(config_path, 'r') as f:
        config = yaml.safe_load(f)

    node_packages = {}

    if 'cdrNodes' in config:
        for node_name, node_config in config['cdrNodes'].items():
            if not node_config.get('enabled', False):
                continue

            packages = []

            # Extract from package_registry.startup_installation_specs
            if 'modules' in node_config and 'persistence' in node_config['modules']:
                persistence = node_config['modules']['persistence']
                if 'config' in persistence:
                    specs = persistence['config'].get('package_registry.startup_installation_specs', '')

                    # Parse the classpath references
                    pattern = r'classpath:/config_seeding/(package-[^\s]+\.json)'
                    matches = re.findall(pattern, specs)

                    for package_file in matches:
                        # Read the package JSON file
                        package_path = config_path.parent / 'packages' / package_file
                        # A missing file is an error: leaving the package out
                        # would make a wanted version look unwanted.
                        with open(package_path, 'r') as pf:
                            packages.append(json.load(pf))

            node_packages[node_name] = packages

    return node_packages


def load_packages_from_dir(packages_dir: Path) -> List[Dict]:
    """Load all packages from the packages directory, in file name order"""
    packages = []

    for package_file in sorted(packages_dir.glob('package-*.json')):
        with open(package_file, 'r') as f:
            packages.append(json.load(f))

    return packages


def get_enabled_nodes(config_path: Path) -> List[str]:
    """Get list of enabled nodes from config"""
    with open(config_path, 'r') as f:
        config = yaml.safe_load(f)

    nodes = []
    if 'cdrNodes' in config:
        for node_name, node_config in config['cdrNodes'].items():
            if node_config.get('enabled', False):
                nodes.append(node_name)

    return nodes


def main():
    parser = argparse.ArgumentParser(
        description='Synchronize FHIR IG packages across SmileCDR nodes',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__
    )

    parser.add_argument(
        '--base-url',
        default=os.getenv('SMILECDR_BASE_URL'),
        help='SmileCDR base URL (default: from SMILECDR_BASE_URL env var)'
    )

    parser.add_argument(
        '--auth',
        default=os.getenv('SMILECDR_AUTH_BASIC'),
        help='Base64 encoded basic auth credentials (default: from SMILECDR_AUTH_BASIC env var)'
    )

    parser.add_argument(
        '--nodes',
        required=True,
        help='Comma-separated list of node names or "all" for all enabled nodes'
    )

    parser.add_argument(
        '--source',
        choices=['config', 'packages-dir', 'custom'],
        default='config',
        help='Package source: config, packages-dir, or custom'
    )

    parser.add_argument(
        '--packages',
        help='Custom packages JSON (required if source=custom)'
    )

    parser.add_argument(
        '--config-dir',
        type=Path,
        default=Path('smile/module-config'),
        help='Path to the smile/module-config directory'
    )

    parser.add_argument(
        '--dry-run',
        action='store_true',
        default=False,
        help='Show what would be done without making changes'
    )

    parser.add_argument(
        '--force-reinstall',
        action='store_true',
        default=False,
        help='Install packages that are already stored again. Never uninstalls first, so the server '
             'uses its stored copy and does not fetch the package again'
    )

    parser.add_argument(
        '--remove-versions',
        default='',
        help='The versions to uninstall, as id@version separated by spaces (default: none). The run is '
             'refused if the package source or the node\'s seed wants one of them, or a wanted package '
             'declares one as a dependency'
    )

    parser.add_argument(
        '--skip-uninstall',
        action='store_true',
        default=False,
        help='Accepted for older callers; removing nothing is now the default'
    )

    args = parser.parse_args()

    # Validate required arguments
    if not args.base_url:
        parser.error('--base-url is required (or set SMILECDR_BASE_URL env var)')

    if not args.auth:
        parser.error('--auth is required (or set SMILECDR_AUTH_BASIC env var)')

    if args.source == 'custom' and not args.packages:
        parser.error('--packages is required when source=custom')

    try:
        remove_versions = parse_removals(args.remove_versions)
    except ValueError as e:
        parser.error(f'--remove-versions: {e}')

    if args.skip_uninstall and remove_versions:
        parser.error('--skip-uninstall and --remove-versions contradict each other')

    # Determine target nodes
    config_path = args.config_dir / 'simplified-multinode.yaml'

    if args.nodes == 'all':
        if not config_path.exists():
            print(f"Error: Config file not found: {config_path}")
            sys.exit(1)
        nodes = get_enabled_nodes(config_path)
    else:
        nodes = [n.strip() for n in args.nodes.split(',')]

    # Load package configurations
    try:
        # The seed is read for every source: the versions it wants are kept.
        seed = load_packages_from_config(config_path) if config_path.exists() else None

        if args.source == 'config':
            if seed is None:
                print(f"Error: Config file not found: {config_path}")
                sys.exit(1)
            all_packages = None

        elif args.source == 'packages-dir':
            packages_dir = args.config_dir / 'packages'
            if not packages_dir.exists():
                print(f"Error: Packages directory not found: {packages_dir}")
                sys.exit(1)
            all_packages = load_packages_from_dir(packages_dir)

        else:  # custom
            all_packages = json.loads(args.packages)
    except (OSError, ValueError) as e:
        print(f"Error: Could not read the packages: {e}")
        sys.exit(1)

    if remove_versions:
        unseeded = [n for n in nodes if not (seed or {}).get(n)]
        if unseeded:
            print(f"Error: --remove-versions needs the seed of each node, to know which versions "
                  f"to keep; {config_path} has none for: {', '.join(unseeded)}")
            sys.exit(1)
        # Before any request to the server, so a refused run changes nothing.
        cache: Dict[str, Dict[str, str]] = {}

        def declared(package: Dict) -> Dict[str, str]:
            key = package_key(package)
            if key not in cache:
                cache[key] = declared_dependencies(package, args.config_dir / '..' / '..' / 'ig-packages')
            return cache[key]

        for node_name in nodes:
            refusals = removal_refusals(remove_versions, [*(all_packages or []), *seed[node_name]], declared)
            if refusals:
                print(f"Error: --remove-versions is refused for {node_name}, and nothing was changed:")
                for refusal in dict.fromkeys(refusals):
                    print(f"  - {refusal}")
                sys.exit(1)

    # Initialize sync manager
    syncer = SmileCDRPackageSync(
        base_url=args.base_url,
        auth_header=args.auth,
        dry_run=args.dry_run
    )

    # Print header
    print("=" * 80)
    print("SmileCDR Package Synchronization")
    print("=" * 80)
    print(f"Base URL: {args.base_url}")
    print(f"Target nodes: {', '.join(nodes)}")
    print(f"Package source: {args.source}")
    print(f"Dry run: {args.dry_run}")
    print(f"Force reinstall: {args.force_reinstall}")
    print(f"Remove versions: {', '.join(f'{n}@{v}' for n, v in remove_versions) or 'none'}")
    print("=" * 80)

    # Process each node
    all_success = True

    for node_name in nodes:
        # Get packages for this node
        seed_packages = (seed or {}).get(node_name, [])
        desired_packages = seed_packages if all_packages is None else all_packages

        # Sync the node
        # Only the seed config is a node's whole desired list, so only then is
        # a stored package id it does not list worth reporting.
        success = syncer.sync_node(node_name, desired_packages, args.force_reinstall,
                                   remove_versions,
                                   report_unlisted=args.source == 'config',
                                   seed_packages=seed_packages)
        if not success:
            all_success = False

    # Print summary
    print(f"\n\n{'=' * 80}")
    print("SUMMARY")
    print(f"{'=' * 80}")

    if args.dry_run and all_success:
        print("✅ DRY RUN COMPLETED - No changes were made")
        print("   Remove --dry-run to carry out the plan above")
    elif args.dry_run:
        print("❌ DRY RUN FAILED - No changes were made; a real run would fail too (see above)")
        sys.exit(1)
    elif all_success:
        print("✅ ALL OPERATIONS COMPLETED SUCCESSFULLY")
    else:
        print("⚠️  COMPLETED WITH ERRORS - Check logs above for details")
        sys.exit(1)

    print(f"{'=' * 80}")


if __name__ == '__main__':
    main()
