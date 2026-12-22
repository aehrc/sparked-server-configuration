# Sparked FHIR Server Configuration

This repository has two uses:

- **Ask for a change** to the Sparked FHIR services, with a request form.
- **See how the services are set up**, in a published copy of their configuration.

## Ask for a Change

Pick the request that fits and fill in its form. For a bug, a question, an idea or a rollback,
use General.

| Request | What it is for | Usual time |
|---------|----------------|------------|
| [IG release](https://github.com/aehrc/sparked-server-configuration/issues/new?template=01-ig-release-request.yml) | Add a version of a FHIR Implementation Guide | 1 to 2 weeks |
| [Configuration change](https://github.com/aehrc/sparked-server-configuration/issues/new?template=02-configuration-change.yml) | Change how the FHIR server is set up | 1 to 3 weeks |
| [Operational request](https://github.com/aehrc/sparked-server-configuration/issues/new?template=03-operational-request.yml) | Load or clear test data, or ask for maintenance | Hours to days |
| [Terminology content](https://github.com/aehrc/sparked-server-configuration/issues/new?template=04-tx-content-change.yml) | Change what a terminology server holds | 1 to 2 weeks |
| [SMART app registration](https://github.com/aehrc/sparked-server-configuration/issues/new?template=05-smart-app-registration.yml) | Register a SMART on FHIR or OIDC client | 1 to 3 business days |
| [General](https://github.com/aehrc/sparked-server-configuration/issues/new?template=06-general-request.yml) | Report a bug, ask a question or request a rollback | Best effort |

### What happens next

1. You get a comment confirming that the request was received.
2. The Sparked team reviews it and replies on the issue, with any questions.
3. The team does the work. Nothing runs automatically from an issue.
4. The team comments when it is done. You check the result and say whether it works.

The [service catalogue](docs/SERVICE-CATALOGUE.md) describes each request and what the labels mean.

## See What Is Running

These files are a published copy. The Sparked team maintains them elsewhere and publishes them
here, so an edit made here would be overwritten. To change one, raise a request.

| Path | What it holds |
|------|---------------|
| [`igs.yaml`](igs.yaml) | The IG versions each service should have. [`igs.json`](igs.json) is the same list for programs. |
| [`events/`](events/) | The dates and details of each event |
| [`docs/participants/`](docs/participants/) | The guide for each event's participants |
| [`smile/`](smile/) | The FHIR server's configuration |
| [`ig-packages/`](ig-packages/) | IG packages that are not on packages.fhir.org |
| [`docs/adr/`](docs/adr/) | Why the main decisions were made |

## The Services

| Service | Address |
|---------|---------|
| Sparked Dev FHIR Server | `https://smile.sparked-fhir.com/aucore/fhir/DEFAULT` |
| Sparked terminology server | `https://tx.dev.hl7.org.au/fhir` |
| Inferno test site | `https://inferno.hl7.org.au` |

The Sparked Dev FHIR Server is hosted by CSIRO for the Sparked program. It is not a reference
implementation, and it is separate from the HL7 AU reference server at `fhir.hl7.org.au`. A
change to a system that HL7 Australia hosts needs its agreement first.

To connect an app, see the [SMART App Registration Guide](docs/SMART-APP-REGISTRATION.md).

## Help

- Ask a quick question in the
  [Sparked FHIR Server topic](https://chat.fhir.org/#narrow/channel/179173-australia/topic/Sparked.20FHIR.20Server)
  on the FHIR Zulip.
- Report a security problem privately, as [SECURITY.md](SECURITY.md) describes.
- To suggest a change to the forms or these pages, see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Apache License 2.0. See [LICENSE](LICENSE).
