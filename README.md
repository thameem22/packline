# Packline

Users publish a **schema** for their dataset and export its data as **packages**. Packline runs each
package through a **pipeline** that fits it to the schema, and publishes the result to a catalog as
a **base view**. Any base view can be exported again as a package.

```
                 published schema
                        |
package (.zip)  ->  pipeline  ->  base view v1, v2, ...  ->  package (.zip)
```

| Term | Meaning |
|---|---|
| **Dataset** | A named collection with an owner. Everything below belongs to one. |
| **Schema** | The tables the dataset provides, with typed columns, primary keys and foreign keys. |
| **Package** | A zip file with a `manifest.yaml` and one CSV or JSON Lines file per table. |
| **Pipeline** | An ordered list of cleaning steps and the base view they publish to. |
| **Base view** | The tables of the published schema, filled with data and stored in the catalog. |
| **Version** | An immutable snapshot of a base view. Every successful run adds one. |

## Setup

Needs Python 3.12 or later. The catalog is a SQLite database and data is kept in local files, so
there is nothing else to install.

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
uvicorn --factory packline.main:create_app --port 8000
```

API docs are at http://localhost:8000/docs.

## Walkthrough

`examples/retail` holds a schema and a small shop export that doesn't quite match it: a duplicate
customer, different column names, a quantity stored as text and no `channel` column. Build a package
from it:

```bash
packline pack examples/retail -o examples/retail.zip
```

Create the dataset, publish its schema, upload the package and define the pipeline:

```bash
curl -X POST localhost:8000/datasets -H "Content-Type: application/json" \
  -d '{"name": "retail", "title": "Retail", "owner": "shop-team"}'
curl -X POST localhost:8000/datasets/retail/schema -H "Content-Type: application/json" \
  -d @examples/retail/schema.json
curl -X POST localhost:8000/datasets/retail/packages -F "file=@examples/retail.zip"
curl -X POST localhost:8000/datasets/retail/pipelines -H "Content-Type: application/json" \
  -d @examples/retail/pipeline.json
```

Run it, then look at the base view it published:

```bash
curl -X POST localhost:8000/datasets/retail/pipelines/load_retail/runs \
  -H "Content-Type: application/json" -d '{"package_version": "2026.01"}'
curl localhost:8000/datasets/retail/base-views/retail_base
curl localhost:8000/datasets/retail/base-views/retail_base/versions/1/tables/orders/rows
```

Export it. The response has an `id` to download with:

```bash
curl -X POST localhost:8000/datasets/retail/base-views/retail_base/exports \
  -H "Content-Type: application/json" -d '{"format": "csv"}'
curl -o retail_base.zip localhost:8000/exports/<id>/download
```

## Packages

```yaml
format: packline/v1
dataset: retail
version: "2026.01"
mode: FL                   # full export: the package holds every row of every table
tables:
  - name: orders
    file: tables/orders.csv
    format: csv            # or jsonl
    null_value: ""         # CSV only: the text that means null
    primary_key: [order_id]
    columns:
      - { name: order_id, type: integer, nullable: false }
      - { name: customer_id, type: integer }
    foreign_keys:
      - { columns: [customer_id], references: customers, referenced_columns: [customer_id] }
```

- Column types: `string`, `integer`, `decimal`, `boolean`, `date`, `timestamp`.
- Timestamps are stored in UTC. One without an offset is taken as UTC.
- Foreign keys must reference the other table's primary key.
- `sha256` is optional per table. `packline pack` fills it in, and uploads check it.
- `packline inspect <package>` lists a package's tables and checks its data.

## Pipeline steps

| Step | Fields | Notes |
|---|---|---|
| `rename_table` | `to` | Foreign keys are updated |
| `drop_table` | | Fails if another table references it |
| `rename_columns` | `columns` (old to new) | Keys are updated |
| `drop_columns` | `columns` | Also drops foreign keys that use them; primary keys are protected |
| `cast_column` | `column`, `to`, `on_error` | `on_error` is `fail` (default) or `null` |
| `fill_nulls` | `column`, `value` | |
| `filter_rows` | `column`, `op`, `value` | Keeps matches. `eq ne gt gte lt lte in is_null not_null` |
| `deduplicate` | `keys`, `keep` | Defaults to the primary key and the `first` row |

Every step also takes a `table`.

### Adapting to the schema

After the last step, the tables are fitted to the dataset's published schema:

- A missing optional column is added as null.
- A type is converted if no value can be lost: `integer` to `decimal`, `date` to `timestamp`, and
  anything to `string`.
- Keys, nullability and column order come from the published schema.
- Any other difference fails the run, and all of them are listed. Use steps to fix these, for
  example `cast_column` for other types or `drop_columns` for columns the schema doesn't have.

The changes made are saved as `notes` on the run's `adapt_schema` stage.

The data is then checked for nulls, duplicate primary keys and broken foreign keys. If any stage
fails, the run is saved as `failed` with the reason, and the latest version of
the base view stays as it was.

## Configuration

Set these as environment variables or in `.env`.

| Variable | Default |
|---|---|
| `PACKLINE_DATA_DIR` | `data` |
| `PACKLINE_DATABASE_URL` | SQLite file inside the data directory |
| `PACKLINE_MAX_PACKAGE_BYTES` | 50 MB |
| `PACKLINE_MAX_UNPACKED_BYTES` | 250 MB |

## Limits

- A dataset's schema is published once and can't be changed afterwards.
- Every package is a full export, and each run replaces all the data in the base view.
- There is no authentication. `owner` is only a label.
- Runs happen inside the request and hold the package's tables in memory.

## Development

```bash
pytest
ruff check .
ruff format --check .
```

```
packline/
  tables/       column types, schemas, integrity checks
  packages/     manifest, CSV and JSON Lines, zip archives
  pipelines/    step definitions, step logic, schema adaptation, runner
  api/          HTTP routes
  catalog.py    lookups, publishing, exports
  storage.py    files on disk, including base view data
  models.py     catalog database tables
```

## License

MIT
