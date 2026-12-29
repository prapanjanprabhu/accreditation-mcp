# accreditation-mcp

An MCP server that lets Claude handle NBA and NAAC outcome-based-education work for Indian colleges:

- **CO attainment** per course from CIE marks, university (SEE) results and course exit surveys
- **PO/PSO attainment** per course (from the CO-PO matrix) and per programme (NBA SAR 3.8)
- **Excel evidence reports** ready to attach to SAR criterion 3
- **Evidence mapping**: scan a folder of documents and see which NBA/NAAC criteria have evidence and which have none
- **Blank course templates** for faculty to fill in

Everything runs on your own machine. Marks never leave the college unless you choose to host it.

## Tools

| Tool | What it does |
|---|---|
| `describe_input_format` | Explains the data layout and lists every setting with its default |
| `create_course_template` | Writes a blank course workbook for faculty |
| `validate_course_data` | Finds problems before computing: entries that are not numbers, marks above max, survey ratings outside the scale, duplicate roll numbers, COs missing from the matrix, bad matrix values |
| `compute_course_attainment` | CO attainment (CIE, SEE, direct, indirect, final, target met) + course PO/PSO attainment; optional Excel export |
| `compute_program_attainment` | Programme PO/PSO attainment over many courses, with optional exit/alumni/employer survey; optional Excel export |
| `find_attainment_gaps` | For each CO below target, the smallest number of extra students who would need to reach the student target, in CIE, SEE or both |
| `show_what_if_dashboard` | Interactive dashboard in the chat: move sliders to see how CO and PO attainment would change |
| `list_criteria_frameworks` / `get_criteria` | NBA GAPC 4.0, NAAC binary framework (10 attributes), plus legacy NBA Tier II and NAAC 7-criteria formats |
| `map_evidence_folder` | Maps evidence files to criteria and lists gaps |

## Install

Needs Python 3.10+.

```bash
cd accreditation-mcp
pip install -e .              # add [documents] to read .docx/.pdf text during evidence mapping
```

### Claude Desktop

Settings → Developer → Edit Config, then add:

```json
{
  "mcpServers": {
    "accreditation": {
      "command": "accreditation-mcp",
      "env": { "ACCREDITATION_MCP_ROOT": "C:\\NBA" }
    }
  }
}
```

`ACCREDITATION_MCP_ROOT` is optional. It limits the server to one folder.
If `accreditation-mcp` is not on PATH, use the full path to Python instead:
`"command": "python", "args": ["-m", "accreditation_mcp.server"]`.

#### Windows step by step

1. Install Python 3.10+ from python.org and tick **Add Python to PATH**.
2. In Command Prompt, inside this folder, run `pip install -e .`, then `where accreditation-mcp`
   and copy the path it prints (for example
   `C:\Users\YourName\AppData\Local\Programs\Python\Python312\Scripts\accreditation-mcp.exe`).
3. In Claude Desktop open Settings → Developer → Edit Config and paste the config below, with your
   path. Every `\` must be written twice:

   ```json
   {
     "mcpServers": {
       "accreditation": {
         "command": "C:\\Users\\YourName\\AppData\\Local\\Programs\\Python\\Python312\\Scripts\\accreditation-mcp.exe",
         "env": { "ACCREDITATION_MCP_ROOT": "C:\\NBA" }
       }
     }
   }
   ```

   Create `C:\NBA` and keep your course workbooks there. If the file already lists other servers, add
   the `"accreditation": {...}` entry inside the existing `mcpServers` block instead of a second one.
4. Fully restart Claude Desktop: quit it from the system tray, not just the window close button.
5. Check: the tools menu shows "accreditation" with 10 tools. Copy `samples` into `C:\NBA` and ask
   *"Validate C:\NBA\samples\CS3401_small and compute its CO and PO attainment."* The expected result is
   CO1 = 1.60, CO2 = 1.63, CO3 = 1.22.

If it does not appear, check the JSON for a missing comma or brace and that the `.exe` path is
correct. Errors are listed under Settings → Developer.

### Claude Code

```bash
claude mcp add accreditation -- accreditation-mcp
```

### Shared server on the college network

```bash
export ACCREDITATION_MCP_ROOT=/srv/nba
export ACCREDITATION_MCP_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
accreditation-mcp --http --host 0.0.0.0 --port 8765 --allowed-host nba.example.edu
```

Clients connect to `http://<server>:8765/mcp` and must send the key as `Authorization: Bearer <key>`
(or `X-API-Key`). Requests without it get 401. The server will not start on a non-local address
without a key (`--no-auth` overrides this for a trusted network), or over HTTP at all without
`ACCREDITATION_MCP_ROOT` (`--no-root` overrides this). `ACCREDITATION_MCP_API_KEY_FILE`
reads the key from a file instead. `GET /health` is open and returns `ok`.

The server speaks plain HTTP, so put a reverse proxy with HTTPS in front of it before exposing it.
To use it as a custom connector on claude.ai (web and mobile) it must be reachable from Anthropic's
cloud on a public HTTPS URL; a server on localhost, a college network or a VPN will not work. See
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for a full cloud-server guide. For one person or a few
faculty, the Claude Desktop setup above is simpler and keeps student marks on your own computer.

## Course data

One `.xlsx` workbook with these sheets (or a folder with one CSV/XLSX per table). Old `.xls` files must be
saved as `.xlsx` first. Templates have 11 POs (GAPC 4.0); ask for `po_count` 12 if your curriculum uses 12.

| Sheet | Columns |
|---|---|
| `question_map` | `assessment, question, co, max_marks, choice` — one row per question; `co` may be `CO1,CO2`; `choice` (optional) links either/or questions |
| `cie_marks` | `roll_no, name`, then one column per question named `<assessment>.<question>` (e.g. `CIA1.Q3`) |
| `see_marks` | `roll_no, marks, max_marks` — or `roll_no, grade` (O, A+, A, B+, B, C, U) |
| `survey` (optional) | one row per student, one column per CO, ratings 1–5 |
| `co_po_matrix` | `co, PO1…PO11, PSO1…` with 3/2/1 or blank (up to `PO12` for curricula written before GAPC 4.0) |
| `config` (optional) | `key, value` rows to set this course's targets and weights |

**Blank vs zero:** leave a mark blank (or `AB`, `-`) when a question was not attempted. That covers
either/or questions and absentees: the question is left out of both scored and maximum marks.
Enter `0` when the student attempted it and scored zero.

**Either/or questions:** give the alternatives the same `choice` value, for example `11` for both `11a`
and `11b`. If a student has marks in both, only the better answer counts and a warning names the student.
Without a `choice` value every mark counts, and you get a warning when a pair looks like an either/or.

**Absent in the university exam:** enter `AB` as the mark or grade. By default these students count as
not attaining (0%). Set `see_absent` to `exclude` to leave them out. A blank means "no result" and is
always left out.

**Errors stop the calculation.** Entries that are not numbers, marks above the maximum and ratings
outside the survey scale must be fixed before attainment is computed. A programme calculation skips
such courses and lists them in `failed_courses`. It stops if two files share a course code, because that
course would count twice; give sections of one course their own `course_code`.

**Existing files are kept.** Templates and reports are not written over an existing file unless
`overwrite` is true, and a report can never replace its own input data.

See `samples/CS3401_small` (CSV folder) and `samples/program_CSE/*.xlsx` (workbooks). The sample data is fictional.

## Method

All thresholds and weights are settings. Set them to match your department's OBE policy.

| Step | Default |
|---|---|
| Student attains a CO if their % on that CO's questions ≥ `student_target_pct` | 60% (or `student_target_mode: "class_average"`: above the class average) |
| Level 3 / 2 / 1 if % of students attaining ≥ | 70 / 60 / 50 |
| Direct = `cie_weight` × CIE level + `see_weight` × SEE level | 0.4 / 0.6 |
| Indirect = mean survey rating ÷ 5 × 3 | |
| Final = `direct_weight` × Direct + `indirect_weight` × Indirect | 0.8 / 0.2 |
| Course PO = Σ(strength × CO final) ÷ Σ strength over mapped COs | |
| Programme PO (direct) = average over courses addressing that PO | as in NBA SAR Table 3.8.1 |

The university exam has no question-wise CO split, so its level applies to every CO of the course.

Override for one run, for example:
`{"student_target_pct": 50, "cie_weight": 0.2, "see_weight": 0.8}`.

## What-if dashboard and gap finder

Ask *"Show the what-if dashboard for CS3452"* or *"What is the smallest change that would bring the COs to
target?"* The dashboard uses [MCP Apps](https://modelcontextprotocol.io/docs/extensions/apps). It appears in
clients that support them when the server runs on `mcp` 2.x; elsewhere the same figures come back as text.

Both are projections for planning teaching support. They never change marks or save anything, and they
report how close the nearest students were without roll numbers. "3 more in CIE and 2 more in the SEE"
counts results, so some may be the same students. With `student_target_mode: "class_average"` the
projection assumes the class average stays where it is.

## Criteria data

`src/accreditation_mcp/criteria.json` holds criterion names, marks and the keywords used for evidence
matching. It is plain JSON: edit keywords to match how your college names its files. Sources:

- NBA UG Engineering SAR, GAPC Version 4.0 (August 2024 format, 9 criteria, 1000 marks)
- NAAC Binary Accreditation Framework (10 attributes, 2024 reforms)
- Legacy: NBA Tier II SAR (10 criteria) and NAAC RAF (7 criteria)

Accreditation formats change. Check the current NBA/NAAC manual before submission.
With `read_contents`, documents that cannot be read (scanned, damaged, password-protected, or the
`[documents]` extra is not installed) are listed in `unread_files` and matched by name only.
Evidence mapping shows which files *look* relevant by name; it does not judge whether a metric is met.

## Development

```bash
pip install -e ".[dev]"
pytest                          # includes hand-checked attainment numbers
python samples/make_samples.py samples   # regenerate sample workbooks
```

## Roadmap ideas

- Read marks straight from Moodle (web services API) or Google Sheets
- NIRF data year-over-year checks
- CO-wise question paper analysis (Bloom's level coverage)
- Department-level dashboard across all programmes

## License

MIT
