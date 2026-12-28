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

Needs Python 3.12 or later and PostgreSQL. Package files are kept in a local directory. The catalog
and every base view version are stored in PostgreSQL.

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
export PACKLINE_DATABASE_URL=postgresql+pg8000://USER:PASSWORD@localhost:5432/packline
uvicorn --factory packline.main:create_app --port 8000
```

API docs are at http://localhost:8000/docs.

## Using the API

1. `POST /datasets` creates a dataset.
2. `POST /datasets/{dataset}/schema` publishes its schema. This can be done once.
3. `POST /datasets/{dataset}/packages` uploads a package zip. The form field is `file`.
4. `POST /datasets/{dataset}/pipelines` defines a pipeline.
5. `POST /datasets/{dataset}/pipelines/{name}/runs` runs it against a package version.
6. `GET /datasets/{dataset}/base-views/{name}` returns the latest published version.
7. `GET /datasets/{dataset}/base-views/{name}/versions/{n}/tables/{table}/rows` reads rows.
8. `POST /datasets/{dataset}/base-views/{name}/exports` builds a package from a version.

`packline pack <folder>` builds a package from a folder that holds a `manifest.yaml` and its table
files. `packline inspect <package>` lists the tables and checks the data.

## Packages

```yaml
format: packline/v1
dataset: network
version: "2026.01"
mode: FL                   # full export: the package holds every row of every table
tables:
  - name: readings
    file: tables/readings.csv
    format: csv            # or jsonl
    null_value: ""         # CSV only: the text that means null
    primary_key: [reading_id]
    columns:
      - { name: reading_id, type: integer, nullable: false }
      - { name: station_id, type: integer }
    foreign_keys:
      - { columns: [station_id], references: stations, referenced_columns: [station_id] }
```

- Column types: `string`, `integer`, `decimal`, `boolean`, `date`, `timestamp`.
- Timestamps are stored in UTC. One without an offset is taken as UTC.
- Foreign keys must reference the other table's primary key.
- `sha256` is optional per table. `packline pack` fills it in, and uploads check it.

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
| `PACKLINE_DATABASE_URL` | required, a PostgreSQL URL |
| `PACKLINE_DATA_DIR` | `data` |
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

Tests use the same `PACKLINE_DATABASE_URL`. Each test clears the catalog and the base view schemas
in that database.

```
packline/
  tables/       column types, schemas, integrity checks
  packages/     manifest, CSV and JSON Lines, zip archives
  pipelines/    step definitions, step logic, schema adaptation, runner
  api/          HTTP routes
  catalog.py    lookups, publishing, exports
  storage.py    package files and base view data
  models.py     catalog database tables
```

## License

MIT
