# processor-mef-date-shift

A Pennsieve workflow processor that shifts the dates of a MEF 2 recording, one
file per run.

```
data ──▶ [ processor-mef-date-shift ] ──▶ Pennsieve Dataset
          EEG EKG1-Ref.mef   →   sub-EX01_ses-postimplant_task-clinical_recording-512Hz_ieeg-mef/
                                     EEG EKG1-Ref.mef      (every date shifted)
```

A MEF 2 file is one channel, and it holds the recording's times in three places.
All three are moved by the same whole number of days:

| Where | What is moved |
|---|---|
| The header (bytes 0-1023) | the recording's start time and end time |
| Every data block | the time of the block's first sample |
| The block index, at the end of the file | the time in every entry (one per block) |

The header's checksum and every block's checksum are made to fit. The samples are
not decoded: they are copied as they are, and the file keeps its size.

## What a run does

For the `.mef` file staged into `INPUT_DIR`:

1. **Checks the file before writing anything.** It has to be MEF 2 (2.0 or
   2.1), little-endian, not encrypted, with a start time and a header checksum
   that matches its bytes. Its first and last block have to agree with the index
   and with their own checksums. Nothing may read as a time of the recording
   anywhere outside the three places above (a date in a comment field, or in
   padding at the end, would stay in the copy). A file that fails is refused.
2. **Works out the shift**: a whole number of days, so the time of day stays. By
   default it is whatever moves the header's start time to `START_DATE`
   (2000-01-01) in UTC.
3. **Writes the copy** with every time shifted. On the way each block is checked
   against its index entry. The staged file is not touched.
4. **Reads the finished copy against the staged file**, byte by byte, before it
   counts as done. The copy passes only when nothing differs but those times and
   their checksums, every time moved by exactly the shift, and no time in it is
   still within the original recording's own days. A copy that does not pass is
   deleted and the run fails.
5. Puts the copy, under the file's own name, in
   `OUTPUT_DIR/sub-<subject>[_ses-<session>]_task-<task>_recording-<rate>Hz_ieeg-mef/`.

`<rate>` is the sampling frequency in the file's header: `512Hz`, `1024Hz`. A
frequency that is not whole keeps up to three decimals with `p` for the point
(`499p907Hz`), because a BIDS label may hold only letters and digits.

More than one staged `.mef` file is accepted; each is shifted on its own. The run
ends with every copy in `OUTPUT_DIR`, or with exit code 1 and the reason in the log.

A 930 MB file with 100,000 blocks takes about 8 seconds on a laptop.

### Limits

- **Block checksums.** A block's new checksum is worked out from its old one and
  the change in its time, without reading its samples. That is exact when the old
  checksum was right. The check in step 4 recomputes the first block's, the last
  block's and 64 spread between them from the copy's bytes; a block in between
  whose checksum was already wrong in the recording keeps a wrong one (its time is
  still shifted). The log says how many were recomputed and how many of those were
  wrong in the staged file.
- **Only dates in the file's own time fields are shifted.** The subject name and
  ID fields of the header are not read or changed. Step 1 refuses a file with a
  recording time elsewhere, but text such as a name is not looked for.

## Parameters

All are optional. They arrive as environment variables, and `app.yml` declares
them for the run form.

| Variable | Default | Purpose |
|---|---|---|
| `INPUT_DIR` | `/data/input` | What the data-source staged. Set by the platform |
| `OUTPUT_DIR` | `/data/output` | What the data-target uploads. Set by the platform |
| `START_DATE` | `2000-01-01` | The date (UTC) the recording starts on after the shift |
| `OFFSET_DAYS` | `auto` | A whole number of days to shift by (negative is earlier). `auto`: whatever reaches `START_DATE` |
| `SUBJECT` | `auto` | Subject label for the folder name (`EX01` or `sub-EX01`). `auto`: read `sub-<label>` from the staged file's path; the run fails if the path names none |
| `SESSION` | `auto` | Session label (`postimplant` or `ses-postimplant`). `auto`: read `ses-<label>` from the staged path; left out of the name if the path names none |
| `TASK` | `clinical` | Task label for the folder name |

**One file per run, and the files of a subject.** With `OFFSET_DAYS=auto` each
file is moved by its own number of days, so every file lands on `START_DATE`. That
is right when all of a subject's files start on the same day. If they do not (two
recordings days apart, or channels that start either side of midnight UTC), give
every one of them the same `OFFSET_DAYS`, or the time between them is lost.

**The run log is private.** It prints the shift (`moved by -5646 days`), and the
shift together with the shifted date gives the real date. Treat a run's log like
the recording itself.

## Where the output goes in the dataset

The processor decides the new folder's name and what is in it. Where that folder
is uploaded to is `TARGET_FOLDER`, a setting of the workflow's output (the
Pennsieve Dataset target), filled in when the run is started. It is not something
`app.yml` can set.

Set `TARGET_FOLDER` to the folder the original file is in, without the new
folder's name:

```
TARGET_FOLDER = primary/sub-EX01/ses-postimplant/ieeg
result        = primary/sub-EX01/ses-postimplant/ieeg/sub-EX01_ses-postimplant_task-clinical_recording-512Hz_ieeg-mef/EEG EKG1-Ref.mef
```

The target keeps the processor's folder, so putting the new folder's name into
`TARGET_FOLDER` as well nests it twice.

## Running it

```sh
make test      # standard library + pytest, no Docker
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

## On Pennsieve

1. Publish a GitHub release. Pennsieve builds the image from it and reads
   `app.yml` for the run form. A release tag is never rebuilt: a change needs a
   new tag.
2. A workflow with this app as its one step, a file input and a Pennsieve Dataset
   output. `workflows/mef-date-shift-test.json` is such a definition for
   `POST /compute/workflows/definitions` (put your organization id and the
   release tag in it).
3. Start a run on one `.mef` package from Analysis → Runs → Configure Run, with
   `TARGET_FOLDER` as above. To go down a list of files, each with its subject,
   session, folder and offset filled in, use `run_mef_date_shift.py` in
   asset-workflow-script.

Still to confirm from a run's log: whether the data-source stages the file with
its dataset folders (then `SUBJECT` and `SESSION` can stay `auto`) or flat (then
they have to be given). The log's `Staged in INPUT_DIR` lines show which.

## Layout

```
processor/
  main.py          the run: find the staged file, name the folder, write and check the copy, exit codes
  mef_header.py    the header: checks, times, sampling frequency, the shifted header
  mef_file.py      the blocks and the block index: the check before, the shift, the check after
  checksum.py      the MEF checksum, and how a block's changes with its time
tests/             synthetic files only, no real recording
app.yml            manifest the platform reads: runtime, parameters, input/output
workflows/         a workflow definition to register
Dockerfile         python 3.12, nothing to install
```

`mef_file.py` and `checksum.py` follow pennsieve-curate's `timeseries/mef.py`. The
code is copied, not shared: a fix in one has to be made in the other.
