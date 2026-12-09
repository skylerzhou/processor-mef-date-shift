# processor-mef-date-shift

A Pennsieve workflow processor that shifts the dates of a MEF 2 recording, one
file per run.

```
mef-file ──▶ [ processor-mef-date-shift ] ──▶ Pennsieve Dataset
              EEG EKG1-Ref.mef   →   sub-EX01_ses-postimplant_task-clinical_recording-512Hz_ieeg-mef/
                                         EEG EKG1-Ref.mef      (header dates shifted)
```

> **This version shifts the header only.** A MEF 2 file holds its times in three
> places: the header, the start of every data block, and every entry of the block
> index. Only the header's start and end time are moved so far. The blocks and the
> index still hold the real dates, so **the output is not de-identified yet** and a
> reader that takes its times from the index still shows the real date. The run log
> says so at the end of every run. See [What comes next](#what-comes-next).

## What a run does

For the `.mef` file staged into `INPUT_DIR`:

1. Reads the 1024-byte header and refuses the file unless it is MEF 2
   (2.0 or 2.1), little-endian, not encrypted, with a start time and a header
   checksum that matches its bytes.
2. Works out the shift: a whole number of days, so the time of day stays. By
   default it is whatever moves the header's start time to `START_DATE`
   (2000-01-01) in UTC.
3. Writes a copy with three header fields changed: the start time, the end time
   (moved by the same days), and the header checksum. Every other byte of the file
   is copied as it is. The staged file is not touched.
4. Puts the copy, under the file's own name, in
   `OUTPUT_DIR/sub-<subject>[_ses-<session>]_task-<task>_recording-<rate>Hz_ieeg-mef/`.

`<rate>` is the sampling frequency in the file's header: `512Hz`, `1024Hz`. A
frequency that is not whole keeps up to three decimals with `p` for the point
(`499p907Hz`), because a BIDS label may hold only letters and digits.

More than one staged `.mef` file is accepted; each is shifted on its own. The run
ends with every copy in `OUTPUT_DIR`, or with exit code 1 and the reason in the log.

## Parameters

All are optional. They arrive as environment variables.

| Variable | Default | Purpose |
|---|---|---|
| `INPUT_DIR` | `/data/input` | What the data-source staged. Set by the platform |
| `OUTPUT_DIR` | `/data/output` | What the data-target uploads. Set by the platform |
| `START_DATE` | `2000-01-01` | The date (UTC) the recording starts on after the shift |
| `OFFSET_DAYS` | `auto` | A whole number of days to shift by (negative is earlier). `auto`: whatever reaches `START_DATE` |
| `SUBJECT` | `auto` | Subject label for the folder name (`EX01` or `sub-EX01`). `auto`: read `sub-<label>` from the staged file's path; the run fails if the path names none |
| `SESSION` | `auto` | Session label (`postimplant` or `ses-postimplant`). `auto`: read `ses-<label>` from the staged path; left out of the name if the path names none |
| `TASK` | `clinical` | Task label for the folder name |

**One file per run, and the channels of a recording.** With `OFFSET_DAYS=auto`
each file is moved by its own number of days. The channels of one recording
normally start at the same moment, so they get the same shift. If two channels
start on different UTC days, each still lands on `START_DATE` and they end up a
day apart. The run log prints the shift (`moved by -5646 days`): when a
recording's files do not all show the same number, run them again with that
number as `OFFSET_DAYS`.

**The run log is private.** The shift together with the shifted date gives the
real date. Treat a run's log like the recording itself.

## Running it

```sh
make test      # 38 tests, standard library + pytest, no Docker
make run       # build the image and run it on data/input
```

For `make run`, put one `.mef` file under `data/input/`, either with its folders
(`data/input/primary/sub-01/ses-01/ieeg/x.mef`) or flat with the subject given:

```sh
SUBJECT=EX01 SESSION=postimplant make run
```

Without Docker:

```sh
INPUT_DIR=data/input OUTPUT_DIR=data/output SUBJECT=EX01 python3 -m processor.main
```

`data/` is in `.gitignore`: recordings never go into the repo.

## Putting it on Pennsieve

1. Connect the GitHub repository under Settings → Platform Integrations and
   publish a release (`v0.0.1`). The
   platform builds the image from the release; `app.yml` gives it the parameters
   for the run form.
2. Put your organization id into
   `workflows/mef-date-shift-test.json` and register it:

   ```sh
   export TOKEN="<session-token>"
   export BASE="https://api2.pennsieve.net/compute/workflows"   # dev
   curl -X POST "$BASE/definitions" -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" -d @workflows/mef-date-shift-test.json
   ```
3. Start a run on one `.mef` package, from Analysis → Runs → Configure Run or:

   ```sh
   curl -X POST "$BASE/runs" -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" -d '{
     "workflowInstanceConfiguration": {
       "workflowId": "<workflow-uuid>",
       "computeNodeId": "<compute-node-uuid>",
       "processorConfigs": [
         {"nodeId": "processor-mef-date-shift", "version": "v0.0.1", "executionTarget": "standard"}
       ]
     },
     "datasetId": "<dataset with write permission>",
     "dataSources": { "mef-file": { "packageIds": ["<the .mef file package id>"] } },
     "dataTargets": { "shifted-output": { "params": {
       "UPLOAD_BUCKET": "<bucket>",
       "TARGET_FOLDER": "primary/sub-EX01/ses-postimplant/ieeg" } } },
     "processorParams": { "processor-mef-date-shift": { "SUBJECT": "EX01", "SESSION": "postimplant" } }
   }'
   ```

`TARGET_FOLDER` is what places the new folder next to the original files: the
processor only decides the folder's name and what is in it.

### To confirm on the first run

These are not in the Pennsieve docs, and the first run's log and result answer them:

- **How the file is staged.** The log lists `INPUT_DIR`. If the file is there with
  its dataset folders (`primary/sub-…/ses-…/ieeg/x.mef`), `SUBJECT` and `SESSION`
  can stay `auto`. If it is staged flat, they have to be given, as above.
- **Whether the data-target keeps the folder.** The processor writes
  `OUTPUT_DIR/<folder>/<file>`. Check that the dataset shows
  `<TARGET_FOLDER>/<folder>/<file>` and not the file alone.
- **How `TARGET_FOLDER` is passed through the API.** The docs describe it as a
  field of the Configure Run form; as a `dataTargets` param it is an assumption.

## Layout

```
processor/
  main.py          the run: find the staged file, name the folder, write the copy, exit codes
  mef_header.py    the MEF 2 header: checks, times, sampling frequency, checksum, the shift
tests/             synthetic headers only, no real recording
app.yml            manifest the platform reads: runtime, parameters, input/output
workflows/         the workflow definition to register
Dockerfile         python 3.12, nothing to install
```

## What comes next

In this order, each on top of the last:

1. Shift the time at the start of every data block, with each block's checksum.
2. Shift the time in every entry of the block index.
3. Check the copy against the original before the run reports success: nothing
   changed but those times and checksums, and no time of the original recording
   is left.

The offsets and the checksum for all three are the ones `mef_header.py` documents;
steps 1 and 2 walk the index the header points to (bytes 816-831).
