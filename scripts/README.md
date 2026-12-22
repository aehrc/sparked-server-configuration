# Scripts

These scripts prepare and check the files in this repository. The workflows run most of them; you
can run them on your own computer too. Server operations are run by the Sparked team outside this
repository: to ask for one, see the [Service Catalogue](../docs/SERVICE-CATALOGUE.md).

Install what they need first:

```bash
pip install -r events/requirements.txt -r scripts/requirements.txt
```

| Script | What it does |
|--------|--------------|
| `ig_catalogue.py` | Checks `igs.yaml` and renders `igs.json` from it |
| `smile_seed.py` | Renders the server's package list from `igs.yaml` |
| `render_smile_mapped_files.py` | Renders `smile/deploy/mapped-files.yaml` |
| `render_event.py` | Renders each event's participant guide and checklist from its manifest |
| `ig_request.py` | Turns an IG Release request into a catalogue change |
| `ig_watch.py` | Looks for new versions of the packages in `igs.yaml` |
| `update_tx_helm_values.py` | Edits the terminology server package lists |
| `issue_field_checks.js` | Reads and checks the fields of a request |

To check the files the way a pull request does:

```bash
python scripts/ig_catalogue.py --check
python scripts/smile_seed.py --check
python scripts/render_smile_mapped_files.py --check
python scripts/render_event.py --check
```

The tests are the `test_*` files. Run one with `python scripts/test_ig_catalogue.py` or
`node scripts/test_issue_field_checks.js`.
