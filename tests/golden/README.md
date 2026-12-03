# Golden tfvars fixtures

`tfvars-full.json` and `tfvars-tier1.json` are the tfvars that `scripts/generate_tfvars.py`
(through `scripts/topology.py`) produces at each scope for the CSVs recorded in `source.json`. The
generator must reproduce them byte for byte. `source.json` records the hash of the CSVs in their
canonical form (`topology.dump()`: no BOM, LF line endings, no unnamed columns, shortest float form).

```bash
python -m unittest tests.test_golden_tfvars
```

The test skips if the CSVs no longer match `source.json`.

Fixtures are regenerated with the parser itself, starting from a commit where the test passes. Regenerate them in the same commit as the change to the CSVs or the
generator, so the fixture diff shows exactly what that change did to the tfvars:

```bash
python scripts/generate_tfvars.py --scope=full --base=grayspace/2026.11 --output-file=tests/golden/tfvars-full.json
python scripts/generate_tfvars.py --scope=tier1 --base=grayspace/2026.11 --output-file=tests/golden/tfvars-tier1.json
```

Then update `source.json`: `csv_sha256` (`sha256sum *.csv | sha256sum`, run in the CSV directory), the commit, and `generated_by`.

## Output order is part of the contract

`scripts/topology.py` returns rows in a fixed order that isn't simply CSV order. It matters: vnets are named
`v100`, `v101`, … by a counter as links are processed, so a different link order renames every
vnet, and Terraform would replace the networks of a running deployment. The rules below were
checked against both fixtures. "Reversed" means a node's relationships are walked newest first,
i.e. in reverse CSV row order.

| Output | Order |
|---|---|
| `routers` (both scopes) | ISPs in `isps.csv` order; within each ISP, its routers in reverse `routers.csv` order |
| Links, full scope | Locations in `locations.csv` order; for each location, the routers located there in reverse `located_in.csv` order; for each such router, the connections *ending* at it in reverse `connections.csv` order |
| Links, tier1 scope | ISPs in `isps.csv` order; for each ISP, its routers in reverse `operated_by.csv` order; for each, the connections ending at it in reverse `connections.csv` order |
| `core_dns`, `core_ca`, `locations` | CSV order |

In `networks`, the 218 links come first, then 105 customer networks in router order, then the 4
core CA networks. Clients are not yet characterized; the test will catch any difference.

Changing these orders later is a deliberate migration (stable vnet names, or Terraform `moved`
blocks), not a cleanup.
