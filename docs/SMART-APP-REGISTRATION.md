# SMART App Registration Guide

How to get a SMART on FHIR or OIDC client for the Sparked Dev FHIR Server, and how to connect with it.

> **Coming to an event?** Read its [participant guide](participants/) first. It says which shared client to use, with its redirect URIs and scopes.

## Key Endpoints

| What | URL |
|------|-----|
| FHIR base | `https://smile.sparked-fhir.com/aucore/fhir/DEFAULT` |
| SMART configuration | `https://smile.sparked-fhir.com/aucore/fhir/DEFAULT/.well-known/smart-configuration` |
| OpenID configuration | `https://smile.sparked-fhir.com/aucore/smartauth/.well-known/openid-configuration` |
| Authorize | `https://smile.sparked-fhir.com/aucore/smartauth/oauth/authorize` |
| Token | `https://smile.sparked-fhir.com/aucore/smartauth/oauth/token` |

A client in a tenant other than `DEFAULT` uses `https://smile.sparked-fhir.com/aucore/fhir/<TENANT>` as its FHIR base.

## Client Types

| Feature | SMART App Launch | Backend Service |
|---------|------------------|-----------------|
| Use it for | Apps a person signs in to | Server to server, with no user |
| Grant types | Authorization code, refresh token | Client credentials |
| Client secret | None (public client, PKCE with `S256`) | Yes |
| Redirect URIs | Required | Not needed |
| Typical scopes | `launch/patient patient/*.read openid fhirUser offline_access` | `system/*.read` |
| Access token lifetime | 1 hour | 1 hour |
| Refresh token lifetime | 24 hours | Not applicable |

## Request a Client

1. Open a [SMART App Client Registration](https://github.com/aehrc/sparked-server-configuration/issues/new?template=05-smart-app-registration.yml) request and fill in the form:
   - **Client ID**: a unique identifier, such as `my-smart-app`.
   - **Client Name**: the name people see when they approve your app.
   - **Client Type**: SMART App Launch or Backend Service.
   - **Redirect URIs** (SMART App Launch only): one per line. Use `https://`, or `http://` on `localhost`, `127.0.0.1` or `[::1]` for local testing.
   - **Scopes**: separated by spaces. SMART v1 or v2 resource scopes (`patient/`, `user/`, `system/`) are accepted, with `launch`, `launch/patient`, `launch/encounter`, `openid`, `fhirUser`, `profile`, `offline_access` and `online_access`.
   - **Tenant**: leave it blank for the shared `DEFAULT` data, which is read-only. An app that writes needs its own tenant.
2. The Sparked team reviews the request and replies on the issue, with any questions.
3. The team registers the client and comments on the issue with its details and endpoints. Nothing is registered automatically from the issue.
4. Check that your app can connect, and say so on the issue.

The team sends a Backend Service client's secret to you directly. It is never posted in the issue, so please do not post it there either.

If your app needs a login user or a new tenant, say so in the request. The team sets those up as well.

The target is 1 to 3 business days. During an event, asking in the event's help channel is faster.

## Scopes and Permissions

What a token can do depends on its scopes and on the permissions behind it:

- **SMART App Launch**: the permissions are those of the person who signs in.
- **Backend Service**: the permissions are set on the client when it is registered, to match its scopes.

`DEFAULT` is read-only for participants, with or without a token. An app can read and pre-populate from it, but cannot save to it.

The `patient` value in a token response is a bare id, such as `baratz-toni`. Build the reference as `Patient/<id>`.

## Troubleshooting

**The token request returns HTML instead of JSON.** The request went to the login page. Use `/aucore/smartauth/oauth/token`.

**The endpoint is not found.** Check the path:

| Wrong | Correct |
|-------|---------|
| `/aucore/smartauth/authorize` | `/aucore/smartauth/oauth/authorize` |
| `/aucore/smartauth/token` | `/aucore/smartauth/oauth/token` |
| `/aucore/oauth/token` | `/aucore/smartauth/oauth/token` |
| `/aucore/smartauth/.well-known/smart-configuration` | `/aucore/fhir/DEFAULT/.well-known/smart-configuration` |

**HTTP 403 with a valid token.** Check that the token has not expired, that its scopes cover the resource type, and that the request does not write to `DEFAULT`. If it still fails, comment on your registration issue with the time of the request and the response. Do not post the token.

**The redirect is refused.** The redirect URI must match a registered one exactly, including a trailing slash. Ask on your registration issue to add another.

### Test the token endpoint

```bash
# Backend Service: get a token
curl -X POST https://smile.sparked-fhir.com/aucore/smartauth/oauth/token \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "grant_type=client_credentials&client_id=CLIENT_ID&client_secret=CLIENT_SECRET"

# Use it
curl -H "Authorization: Bearer ACCESS_TOKEN" \
  "https://smile.sparked-fhir.com/aucore/fhir/DEFAULT/Patient?_count=1"
```

## Reference

- [SMART App Launch specification](https://hl7.org/fhir/smart-app-launch/)
- [Smile CDR: SMART on FHIR](https://smilecdr.com/docs/smart/)
- [Service catalogue](SERVICE-CATALOGUE.md)
