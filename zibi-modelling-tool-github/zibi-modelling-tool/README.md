# Zibi Modelling Tool

A conceptual modelling and DWH mapping tool that runs as a single HTML file: draw the data objects and how they relate, then record for every attribute users asked for whether it can be delivered, from which table and column, and with which filters. This repo holds the tool, the model file you work on with it, and scripts that turn the model into documentation.

| Folder | What it is |
|---|---|
| `model/model.json` | **The source of truth.** Tables, relations, attributes, status flags, DWH mapping. |
| `editor/index.html` | The Zibi Modelling Tool editor. Plain HTML, runs in Edge or Chrome, no install, no account. |
| `scripts/build.py` | Generates everything in `docs/` and `dist/` from the model file. Python standard library only. |
| `scripts/dbml_to_zbml.py` | Converts DBML into a model file (DBML → ZBML). Same rules as **Import DBML** in the editor. |
| `docs/MODEL.md` | Generated: Mermaid ER diagram, one table per data object, open issues. |
| `docs/mapping.csv` | Generated: attribute → DWH mapping, opens in Excel. |
| `docs/model.dbml` | Generated: paste into dbdiagram.io if you want that view. |
| `dist/zibi_modelling_tool.html` | Generated: **the file to share.** The editor with the model inside. |

## Attribute status

| Flag | Meaning |
|---|---|
| ✅ Available | Exists in the DWH as is. Put the column in *DWH source* (`schema.table.column`). |
| 🔧 Needs logic | Can be derived. Write the calculation in *Logic*. |
| ❌ No data | Not in any source we have. Say why in *Notes*. |
| ❓ To clarify | Definition or source still unclear. |
| ⬜ Not assessed | Nobody has checked it yet. |

## Working in VS Code

1. Open this folder in VS Code and accept the recommended extensions (Mermaid preview, CSV colouring).
2. Start the editor. Either:
   - **Terminal → Run Task → Open editor (local server on port 8765)**, then browse to <http://localhost:8765/editor/>. The model file loads automatically.
   - or double-click `editor/index.html` and press **Open** to pick `model/model.json`.
3. Edit: drag tables, paste the column list (**Paste columns**, straight from Excel), drag attributes onto tables, set status and DWH source. The **Mapping table** view is faster for bulk edits.
4. **Save** (Ctrl+S). In Edge/Chrome the first save asks where: pick `model/model.json`; later saves write straight to it. Other browsers download the file instead, so copy it over the one in `model/`.
5. Build: **Ctrl+Shift+B** (or `python scripts/build.py`). This refreshes `docs/` and `dist/` and lists open issues, such as attributes marked Available without a DWH column.
6. Commit. The model file is formatted one field per line, so diffs and reviews stay readable.

Unsaved edits are kept as a draft in the browser; the editor offers to restore them next time.

## Tables and relations

**Source table and filters.** Every table can name its physical source (`DATABASE.SCHEMA.TABLE`) and a list of filters, one condition per line, combined with AND. The source is shown under the table name on the diagram, the filters at the bottom of the card next to a funnel icon, and the side panel shows the resulting `SELECT … FROM … WHERE …` with a Copy SQL button. Attributes without their own *DWH source* are mapped to `SOURCE.COLUMN` automatically (shown in grey); type a column only when it differs.

**Relations.** Click a relation line on the diagram, or a relation in a table's side panel, to edit it: the two tables, cardinality, Swap direction, label, and the **join columns** on both sides. Pick a column from the list or type a new name; a name the table does not have yet is added to it as a key. Add more pairs for a composite key. Join columns appear on the line (`ORDER_ID`, or `CUSTOMER_KEY → CLIENT_ID` when the names differ), and the columns are tagged **PK** (the "one" side) or **FK** (the "many" side) on the cards. A new relation fills in the join columns by itself when both tables have a column with the same name. Selecting a relation highlights its join columns in both tables; selecting a key column highlights the relations that use it and the columns on their other side, and its side panel lists those relations.

**Big tables.** Drag the bottom edge of a table on the diagram to make it shorter; the attribute list then scrolls inside the table, and the height is saved in the model file. Double-click the edge (or use *Fit to all attributes* in the table's side panel) to show everything again. Tick **Keys only** in the diagram toolbar to show just keys and the columns used in relations; each table says how many attributes are hidden.

**Older model files** open without any action. The editor fills the new fields where it can and says what it changed in a banner: a description that is a plain `SELECT … FROM table [WHERE …]` becomes the source table and filters, and a relation gets its join columns from same-named columns in both tables, or from column names written in brackets at the end of its label (`has (ORDER_ID)`). Nothing is removed. Save to keep the new format.

## Keyboard

| Keys | What happens |
|---|---|
| <kbd>Ctrl</kbd> <kbd>+</kbd> / <kbd>Ctrl</kbd> <kbd>−</kbd> | Zoom the diagram in / out (only the diagram, not the browser page) |
| <kbd>Ctrl</kbd> <kbd>0</kbd> | Diagram back to 100 % (also: click the percentage) |
| <kbd>Ctrl</kbd> + mouse wheel, or trackpad pinch | Zoom around the pointer |
| <kbd>Delete</kbd>, then <kbd>Delete</kbd> again | Delete the selected table, attribute or relation. The first press shows what will be deleted; any other key, a click, or 6 seconds cancels. Holding the key down does not count as a second press. Inside a text field Delete edits the text as usual. On a Mac keyboard <kbd>⌫</kbd> works the same way. |
| <kbd>Ctrl</kbd> <kbd>S</kbd> | Save the model file (<kbd>Ctrl</kbd> <kbd>Shift</kbd> <kbd>S</kbd>: save as) |
| <kbd>Esc</kbd> | Close the dialog or the side panel |

After an attribute is deleted the next one in the same table is selected, so you can keep going with the keyboard.

## Sharing with the organisation

Send or upload `dist/zibi_modelling_tool.html` (Teams, SharePoint, OneDrive, email). It is one self-contained file: colleagues open it in a browser and see the diagram, the mapping table and the status of every attribute. SharePoint usually downloads `.html` files instead of showing them; the downloaded file opens fine.

Colleagues can edit their copy too. To get changes back, they use **Export → Download model JSON** and send the file, or commit it in a pull request. **Export → Download shareable HTML** creates a new single file from whatever is open. Each person works on their own copy; there is no live shared editing in a static file. The repo is where changes come together.

`docs/MODEL.md` renders on GitHub and in the VS Code Markdown preview. An Azure DevOps wiki expects `::: mermaid` … `:::` around the diagram instead of the ```` ```mermaid ```` fence.

## DBML → ZBML (the model file)

ZBML is the nickname for the editor's model file (`model/*.json`). **Export → Copy DBML** turns it into DBML; the converter goes the other way:

- In the editor: **Import DBML**, paste or open a `.dbml` file, choose *Add to the current model* or *Replace the current model*.
- In VS Code: **Run Task → Convert DBML to model**, or

  ```
  python scripts/dbml_to_zbml.py schema.dbml                                  # writes schema.json
  python scripts/dbml_to_zbml.py schema.dbml --merge-into model/model.json
  ```

What comes across: tables → data objects, columns → attributes, `Ref` lines and inline `ref:` settings → relations (`<` and `>` become 1:N, `-` 1:1, `<>` N:M). Primary keys and columns used in a Ref become keys; `decimal`, `numeric`, `float` and similar become measures. Names become readable (`customer_id` → *Customer ID*) unless you untick it or pass `--raw-names`. With *These are DWH tables* (`--dwh`) every column is marked Available with `schema.table.column` as its DWH source, which is a quick way to load the warehouse side and see what is already covered.

The editor's own DBML export writes type, status, DWH source, logic, grain, source table and filters into notes, and relation labels and join columns into `Ref` lines, so editor → DBML → editor keeps them. Relations without join columns cannot be written as a `Ref` and appear as comments. Positions are laid out again, and *Add* never removes or overwrites anything: tables are matched by name, existing attributes are left as they are. Enums, indexes and table groups are skipped.

## Round trip with Excel

**Export → Copy for Excel** puts the mapping on the clipboard with a header row. Edit it in Excel, copy the rows *with* the header, and use **Paste columns** in the editor. Columns are matched by name (Table, Attribute, Type, Status, DWH source, Logic, Notes, Requested by, Priority); existing attributes are updated and new ones added.

## Model file format

```json
{
  "format": "zbml/2",
  "name": "Sales model",
  "entities":   [{ "id": "e_order", "name": "DIM_ORDER", "kind": "dimension", "grain": "One row per order",
                   "source": "ANALYTICS.DW.DIM_ORDER", "filters": ["ORDER_STATUS <> 'CANCELLED'"], "x": 100, "y": 70 }],
  "relations":  [{ "id": "r_order_line", "from": "e_order", "to": "e_line", "card": "1:N", "label": "has",
                   "keys": [{ "from": "a_order_id", "to": "a_line_order_id" }] }],
  "attributes": [{ "id": "a_order_id", "entityId": "e_order", "name": "Order ID", "kind": "key", "status": "unassessed", "dwh": "", "logic": "" }]
}
```

`kind` for tables: `fact`, `dimension`, `undecided`. For attributes: `key`, `attribute`, `measure`. `status`: `available`, `logic`, `nodata`, `clarify`, `unassessed`. `card`: `1:N`, `1:1`, `N:M`, read from `from` to `to`. `keys` are pairs of attribute ids (one in each table); a side can be `""` while it is still unknown. Attributes with `"example": true` are placeholders; **Remove examples** in the editor deletes them.
