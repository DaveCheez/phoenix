# Builder mapping import

This is a JSON file for one vehicle family's builder configuration, plus two
management commands. It names products and options that already exist. It
does not recreate the catalogue, change a price, publish a family, or restore
a database.

The builder app has no catalogue cache. A successful apply does not invent one.
Dry-run and a rejected file do not clear a cache either.

## Commands

Export one family. This only reads the database:

```bash
python manage.py builder_mapping_export --family <family-slug> --output <file.json>
```

`--output -` writes the JSON to standard output.

Preview is the default. It resolves the file against the database it is run
on and prints the plan. It performs no insert, update, or delete:

```bash
python manage.py builder_mapping_import --file <file.json>
python manage.py builder_mapping_import --file <file.json> --dry-run
```

Apply writes only when the whole file is valid. A previous dry-run is not
reused. The apply path validates again inside one transaction:

```bash
python manage.py builder_mapping_import --file <file.json> --apply
```

`--dry-run` and `--apply` together are rejected. JSON is data. The commands
never execute it.

On the server terminal, standard input can be a quoted heredoc:

```bash
python manage.py builder_mapping_import --file - --dry-run <<'EOF'
{
  "version": 1,
  "kind": "phoenix_vanz_builder_mapping",
  "family": {
    "slug": "sprinter-shared",
    "name": "Mercedes Sprinter",
    "make": "Mercedes",
    "model": "Sprinter",
    "year_from": 2006,
    "year_to": 2018
  }
}
EOF
```

PowerShell does not use that heredoc. Pipe a file instead:

```powershell
Get-Content -Raw .\builder-mappings.example.json | python manage.py builder_mapping_import --file - --dry-run
```

`builder-mappings.example.json` is a local test example. It is not production
data and it is not a file to apply to the live site.

## File

Top-level keys:

| Key | Applied |
| --- | --- |
| `version` | Must be `1`. |
| `kind` | Must be `phoenix_vanz_builder_mapping`. |
| `notice` | Ignored. A string is allowed so a file can label itself. |
| `family` | Name, make, model, years, and display order. |
| `wheelbases` | Create or update `code` and `label` for this family. |
| `roof_variants` | Create or update `slug` and `label` for this family. |
| `choices` | Create or update mounting, illustration, and display order. |
| `option_bindings` | Create or update the option a context selects. |
| `external_references` | Ignored on import. Export lists choices outside this family. |
| `catalogue_reference` | Ignored. It is not a catalogue to recreate. |

Any other top-level key is rejected. `published` may be present on the family
and on a choice. It is informational. The importer does not apply it.

A new family or choice is saved with `published` false. An existing family or
choice keeps the publication flag already in the database. Publishing stays a
separate admin action.

## Selectors

Records are matched without database ids.

- A family is its slug.
- A wheelbase is the family plus `code`.
- A roof height is the family plus `slug`.
- A choice is its slug. That slug is unique across families.
- A product is `{"slug": "..."}` only when exactly one product has that slug.
- An option group is that product plus the group name, and the name must match one group.
- An option is that group plus the option name. When the name is repeated in the group, `sku` is required and must match one option.

The group on the binding and the group on the option must be the same product.
The option must belong to that group. Inactive groups and options are rejected.
A missing, duplicate, or ambiguous selector rejects the file. The importer does
not take the first match and does not copy one van's rules onto another.

A binding's product must already be a choice in this family, or be a choice in
the same file. A wheelbase or roof code on a binding must belong to this family.

## What a preview reports

The plan lists creates, changed fields, unchanged records, membership adds and
removes, publication values that will not be imported, unresolved references,
and validation errors. Each error names the file entry. Any error rejects the
whole file. There is no skip-and-continue mode.

Dry-run stops after that plan. It does not open a write transaction.

## What apply changes

Apply locks the family when it already exists, builds the plan again, and
saves only when the plan has no errors. Each create or update calls
`full_clean()` before `save()`. An identical file changes nothing: unchanged
rows are not saved, and an unchanged wheelbase, roof, prerequisite, or
exclusion set is not rewritten.

The importer can create or update:

- the vehicle family, except its slug and publication flag
- wheelbases and roof heights for that family
- choices, except their product, family, and publication flag
- option bindings for that family
- a choice's wheelbases, roof heights, prerequisites, and exclusions when that key is present

It does not create or change products, option groups, options, prices, or
catalogue availability. It does not write carts, guest sessions, orders,
payments, or basket-link rows.

Omission is not deletion for a family, wheelbase, roof height, choice, or
option binding. A binding that is left out of the file stays. A binding is
create or update only.

When a choice includes `wheelbases`, `roof_variants`, `prerequisites`, or
`exclusions`, that list is the membership set. The preview shows additions and
removals. An empty list removes those links. A missing key leaves the current
links. Removing a link does not delete the wheelbase, roof height, choice, or
product it pointed at.

Prerequisites stay in groups. Choices in one group are alternatives. Every
group must be satisfied. The same required choice cannot appear in two groups.
A choice cannot require or exclude itself. A required choice in another family
is allowed when that choice already exists; export names it in
`external_references`.

A choice cannot be moved to another product or family. If that choice is
already in a basket, the error says so.

A group can be bound to one dimension for the family. Several wheelbases, or
several roof heights, may each have their own row. A vehicle binding plus a
wheelbase or roof binding on the same group is rejected, including when the
other dimension is already stored and was omitted from the file.

If a later entry is invalid, nothing from the file is kept. If a write fails
mid-apply, the transaction rolls the whole apply back.

## Limitations

This file is a configuration record for one family. It is not a database
backup and it is not a one-command undo. It does not infer fitment, copy
prices, or publish the builder. Production use waits until this tooling has
been reviewed and released, and until a reviewed file has been dry-run on
that database.
