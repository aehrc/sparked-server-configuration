# Sparked FHIR Services: Service Catalogue

What you can ask the Sparked team for, what to tell us and what happens after you ask.

Every request is an issue raised with a form. Pick the one that fits. If none does, use
[General](#general).

## Requests

### Implementation Guide Release

[Raise a request](https://github.com/aehrc/sparked-server-configuration/issues/new?template=01-ig-release-request.yml)

Add a version of a FHIR Implementation Guide (IG) to the Sparked services: the FHIR server, the
terminology server or the Inferno test sites. [`igs.yaml`](../igs.yaml) lists the versions each
one should have, so check there first.

- **Tell us:** the package id, the version and which services need it.
- **If it is not on packages.fhir.org:** the address of its package.
- **Usual time:** 1 to 2 weeks.
- **To remove a version or go back to an older one:** use [General](#general).

### Configuration Change

[Raise a request](https://github.com/aehrc/sparked-server-configuration/issues/new?template=02-configuration-change.yml)

Change how the FHIR server is set up, such as an endpoint, a module or its access rules.

- **Tell us:** what happens now, what should happen and why. You do not need to know which files change.
- **Usual time:** 1 to 3 weeks. A large change needs a written decision first, which adds 1 to 2 weeks.

### Operational Request

[Raise a request](https://github.com/aehrc/sparked-server-configuration/issues/new?template=03-operational-request.yml)

Load or clear test data, or ask for a refresh, a restart or a backup.

- **Tell us:** what to do, on which server and by when.
- **Usual time:** hours to days.
- **Good to know:** the shared data is used by everyone. We may agree a time with you before we change it.

### Terminology Content Change

[Raise a request](https://github.com/aehrc/sparked-server-configuration/issues/new?template=04-tx-content-change.yml)

Add, remove or change the IG packages on a terminology server.

- **Tell us:** the package id, the versions and which server.
- **Usual time:** 1 to 2 weeks.

### SMART App Registration

[Raise a request](https://github.com/aehrc/sparked-server-configuration/issues/new?template=05-smart-app-registration.yml)

Register a SMART on FHIR app or a backend service, so it can sign in to the FHIR server.

- **Tell us:** the client id and name, the redirect URIs and the scopes.
- **Usual time:** 1 to 3 business days.
- **Read first:** the [SMART App Registration Guide](SMART-APP-REGISTRATION.md).

### General

[Raise a request](https://github.com/aehrc/sparked-server-configuration/issues/new?template=06-general-request.yml)

Report a bug, ask a question, suggest an improvement or ask for a rollback.

- **Tell us:** what you need, or what went wrong and how to repeat it.
- **Usual time:** best effort.

## What Happens After You Ask

1. **You get a comment** confirming that the request was received.
2. **The team reviews it** and replies on the issue, with any questions. We aim to reply within one business day.
3. **The team does the work.** Nothing runs automatically from the issue. Changes to the servers wait while an event is on.
4. **The team comments when it is done**, and asks you to check the result.
5. **You check it** and say on the issue whether it works. The team then closes the request.

These times are targets, not guarantees.

## Labels

| Label | Meaning |
|-------|---------|
| `needs-review` | Waiting for the team to review it |
| `needs-revision` | Waiting for you to change or add something |
| `approved` | Accepted, not started |
| `in-progress` | Being worked on |
| `deployed` | Done, waiting for you to check it |
| `complete` | Checked and finished |
| `blocked` | Waiting on something outside the team |
| `needs:hl7-approval` | Waiting for HL7 Australia to agree |

A label starting with `priority:` shows the urgency.

## Environment Scrutiny

| Service | Hosted by | Extra step |
|---------|-----------|------------|
| Sparked Dev FHIR Server (`smile.sparked-fhir.com`) | CSIRO | None |
| tx.dev (`tx.dev.hl7.org.au`) | CSIRO | None |
| tx.hl7 (`tx.hl7.org.au`) | HL7 Australia | HL7 Australia must agree first |
| HL7 AU reference server (`fhir.hl7.org.au`) | HL7 Australia | HL7 Australia must agree first |
