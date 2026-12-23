# Runbook: recode the 2026 questionnaires to the AHS codebook

Switch the VCT and Outreach questionnaires to the codes of
`SURE_Codebook_Questions_2026.xlsx`. The changes come from an Excel sheet that AHS
confirms first. The codebook, the proposal sheet and the prod questionnaire export it
was made from are in `docs/remap-2026/`. The sheet and the command are described in `sure/remap.py` and
`sure/management/commands/remap_questionnaire.py`.

What changes in one transaction:

- question codes (`SEDFACT-GENDER` → `GENDER`, …) and option codes (gender 1 = Woman, 2 = Man, …)
- every stored client and consultant answer, codes of removed options included
  (old 99 "Don't want to say" → 97, old 97 "Not sure" → 98)
- report fields that refer to a question code or option codes

No question is split. Three VCT questions changed their wording on 1 June 2026
(`PARTNERSGENDER_2026`, `PRACTICES_2026`, `SUFORM_2026`), but AHS decided on 11 Dec 2026
to keep one variable each and note the change in the codebook instead, together with a
general note that 2026 data is to be read with care as the first year of SURE.

The release also renames the codes the app uses in its code, so **the deploy and the
recode belong together**:

| Code in the app | Used for | File |
| --- | --- | --- |
| `GENDER`, `SEX` (1 = Woman/Female, 2 = Man/Male) | gender on report forms | `sure/report_forms.py` |
| `CONSULTANT_reminder` | SMS reminders | `sure/reminder.py` |
| `BIRTHYEAR`, `SEX` | lab order prefill | `frontend/src/components/LabComponent.vue` |

Between the deploy and the commit, these features find no question. Keep that gap to
a few minutes. On the copy of prod, the dry run and the commit took about 3 minutes
each, so the gap is about 7 minutes from the end of `migrate`.

## Before the day

1. **AHS confirms the sheet.** Send `SURE_Remap_2026_proposal.xlsx`. The Note column
   explains each change and lists the open points. Save the confirmed version as
   `SURE_Remap_2026_confirmed.xlsx`.
   - Done 11 Dec 2026: `SURE_Remap_2026_confirmed.xlsx` is
     `SURE_Remap_2026_prod_2026-12-03.xlsx` without the three splits.
   - If AHS renames a code the app uses (table above), change it in the code too.
     The dry run warns when one of these codes would not exist.
2. **No questionnaire edits in the admin** from the proposal until the switch. Every
   new option or question has to be in the sheet, otherwise `apply` refuses with
   "code … is missing in the sheet". Add the missing rows, or write a new sheet with
   `remap_questionnaire template` and copy the confirmed codes into it.
3. **Check SSH access** to `debian@100.72.0.35` (it failed on 25 Nov 2026 with
   "Permission denied (publickey)", it worked on 3 Dec).
4. **Rehearse on a copy of prod** with `docs/remap-2026/rehearse-on-prod-copy.sh`
   (how to run it is at its top). It restores a nightly backup from the restic
   repository `sure` into a throwaway Postgres on appserver, so the data stays on the
   servers, and runs the new image against it: `migrate`, the dry run and the commit
   with the confirmed sheet, with the time each takes (~1 million answers). Keep its
   reports (`rehearsal-dry-run.txt`, `rehearsal-commit.txt`) to compare tonight's
   with. Check the report:
   - only `WARNING:` lines you expect (there should be none; Django's `WARNINGS:`
     header for `axes.W006` at the top is printed by every `manage.py` call)
   - no `moved to the archived` lines, nothing is split

   **Done on 11 Dec 2026**, with backup snapshot `e8d14d02` (11 Dec, 01:21 UTC) and
   image `9759ae3a` (`dev`): restore without errors, 23 migrations in 23 s, dry run
   3 min 16 s, commit 3 min 15 s, no `WARNING:` lines, nothing split, commit report
   equal to the dry run, 0 codes left afterwards. Reports in `docs/remap-2026/`:
   `rehearsal-migrate.txt`, `rehearsal-dry-run.txt`, `rehearsal-commit.txt`.
   Tonight's reports should match them apart from the answer counts.
5. **Staging:** merging into `dev` deploys staging with the new code names, while
   staging still has the old codes. Recode staging right after that deploy with
   `docs/remap-2026/SURE_Remap_2026_staging_2026-12-03.xlsx` (dry run, then
   `--commit`, as on prod). Staging has an older questionnaire version, so its
   options were matched to the proposal by text, not by code (its PHQ-4 options are
   1-4 where prod has 0-3). Options only on staging keep their code. "Snorted and
   injected" in VCT `SUBSTANCEUSE-FORM` gets the free code 4 (apply refuses to merge
   two options into one code). The dry run passed on 3 Dec. If staging was
   edited after 3 Dec, the dry run refuses the sheet: run `template` again.
   `docs/remap-2026/SURE_Remap_2026_prod_2026-12-03.xlsx` is the proposal on a
   fresh prod template (same decisions, current answer counts); nothing was added on
   prod since 25 Nov.
6. **Pick a quiet time,** when no clients fill in questionnaires and no consultants
   work (see "Open sessions" below). Ask AHS for a time without testing hours.

## Staging (3 Dec 2026)

Done:

1. **Sheets made from the databases of 3 Dec.** The servers did not have the
   `remap_questionnaire` command yet, so `collect_rows` and `write_mapping_workbook`
   from `sure/remap.py` ran in `manage.py shell` of each `web` container. That step
   only reads codes and counts answers, and the workbook came back base64 over SSH.
   - Prod: the proposal matched the fresh template row for row, nothing was added
     since 25 Nov. `SURE_Remap_2026_prod_2026-12-03.xlsx` is the proposal with the
     current answer counts. It still needs the confirmation of AHS.
   - Staging: `SURE_Remap_2026_staging_2026-12-03.xlsx`, matched to the proposal as
     described in "Before the day", step 5. Decided by hand: "I'm not sure. /
     Questioning" (`SEDFACT-SEXUALITY` 97) → 98, "I had no sex."
     (`SEXHEALTH-PARTNERSGENDER` 99) → 0, "Snorted and injected."
     (`SUBSTANCEUSE-FORM` 3) → 4.
2. **Deploy:** `dev` pushed with the remap (`54b229e1`), `0064_question_archived`
   is applied on staging. Since then reminders, report form gender and the lab
   prefill find no question on staging, until the commit below.
3. **Sheet copied** into the container: `docker compose cp` fails, the containers are
   read-only. The sheet is streamed into the tmpfs `/tmp` instead (see "On the day",
   step 4). It is gone after a restart of the container, so stream it again after
   every deploy.
4. **Dry run** passed: no `WARNING` lines, report in
   `docs/remap-2026/staging-dry-run-2026-12-03.txt` (also
   `/home/debian/sure/staging/remap-dry-run.txt` on the server). The first attempt
   was refused because two options got the same new code, which `apply` does not
   allow.

Done on staging as well:

5. **Commit** on staging at 14:30 UTC (15:30 Swiss time), took 12 seconds:
   ```bash
   ssh debian@100.72.0.35
   cd /home/debian/sure/staging
   docker compose exec -T web python manage.py remap_questionnaire apply /tmp/remap.xlsx --commit \
     | tee remap-commit.txt
   ```
   It ended with `Saved.` and the report is the same as the dry run
   (`docs/remap-2026/staging-commit-2026-12-03.txt`).
6. **Nothing left to recode:** a fresh `template` applied as a dry run changes 0 codes.
   No `SEDFACT-` codes are left, `GENDER` and `SEX` have 1 = Woman/Female and
   2 = Man/Male, `BIRTHYEAR` and `CONSULTANT_reminder` exist in both questionnaires,
   and the archived `PARTNERSGENDER_2026A`, `PRACTICES_2026A` and `SUFORM_2026A` hold
   39, 35 and 32 answers.

The manual checks of "Checks afterwards" on staging are done.

Staging was recoded with the splits, before AHS decided against them, so its export
still has the three `_2026A` columns while prod will not. That is test data and stays
as it is.

If the SSH login fails with "Permission denied (publickey)", the RSA key is not in
the agent: `ssh-add ~/.ssh/id_rsa`.

## Prod (11 Dec 2026)

Done in the evening, following "On the day" below. Prod had no answers after 17:42.

1. **Backup:** snapshot `708e270d` at 20:26 UTC, `all parts ok`, 154.8 MiB.
   `maintenance` did not resolve by name over Tailscale, its address `100.70.155.74` did.
2. **Sheet** on the server, same sha256 as `SURE_Remap_2026_confirmed.xlsx`.
3. **Deploy:** PR #156 merged at 21:31 Swiss time (`09721ce5`). `migrate` applied the
   same 23 migrations as the rehearsal. **T0 = 21:37:31** Swiss time.
4. **Dry run:** 3 min 13 s, no `WARNING:` lines, nothing split. Same 77 questions and
   codes as the rehearsal, only the order of some `option` lines differs; 227,982
   answers recoded, 654 more than the rehearsal, no count lower.
5. **Commit:** 3 min 9 s, `Saved.`, report equal to the dry run. **T1 = 21:45:37** Swiss time.
6. **Nothing left to recode:** 0. No `SEDFACT-` or `_2026A` codes; `GENDER`, `SEX`,
   `BIRTHYEAR` and `CONSULTANT_reminder` exist in VCT and Outreach, gender 1 = Woman,
   sex 1 = Female.
7. **Open sessions:** no answers at all between T0 and T1, none after T1 on older
   visits. No errors in the web and celery logs since T0.
8. **Checks afterwards:** the questionnaire export matches the codebook in every
   code (differences listed under "After the switch"); the visit export has the new
   column names and codes. Test visits at "1-d/o Teststelle":
   - VCT `SUF-gb2b89w`: gender 2 Man, sex 1 Female, report form gender FtM, reminder
     "4 weeks" due 8 Jan 2027
   - VCT `SUF-w3w9yr5`: gender 2 Man, sex 2 Male, report form gender m
   - Outreach `SUF-nw4dhmf`: gender 2 Man, sex 2 Male, report form gender m,
     reminder "3 months" due 5 Mar 2027 (the app counts a month as 4 weeks)
   - not checked: lab order prefill (not live with any lab or location yet) and a
     filled report form PDF (needs a test result linked to a form)

Reports: `docs/remap-2026/prod-dry-run-2026-12-11.txt`, `prod-commit-2026-12-11.txt`
(also `remap-dry-run.txt` and `remap-commit.txt` in `/home/debian/sure/prod`).

### Second release (11 Dec 2026, 22:50)

PR #160 (`b32a78cc`) brought two fixes found during the checks, tested on staging
first, no migrations:

- a drop-down left on its placeholder ("Please select:") is stored as no answer and
  exports as 99 (#157); the backend also drops such answers from browsers still
  running the old frontend. Staging: `SUF-7dnjntu` without a country exports
  `BIRTHCOUNTRY` 99, `SUF-711vxi8` with Switzerland exports 1 "Switzerland".
- the visit export gets a sheet "Codebook <questionnaire>" per exported
  questionnaire after the visits, which stay on `Sheet1` (#158)

`migrate`: no migrations to apply; prod answers as before. At every start gunicorn
logs `Control server error: [Errno 30] Read-only file system: '/home/app/.gunicorn'`
(gunicorn 26.2, which came with the first release tonight; June's had 26.0):
harmless, see "After the switch".

## On the day

Write down the times, you need them for the checks afterwards.

1. **Backup** the prod database. The nightly backup on `maintenance` (sure-infra,
   "The backup") can be started by hand, so the snapshot is from just before the
   switch:
   ```bash
   ssh debian@maintenance
   sudo systemctl start sure-backup        # waits until it finished
   sudo journalctl -u sure-backup -n 3 -o cat   # "all parts ok"
   sudo bash -c 'set -a; . /etc/sure-backup/backup.env; set +a;
     restic snapshots --host maintenance --path /postgres.psql.sure.dump --latest 1'
   ```
   Note the snapshot ID and check its time. Restoring it is described under
   "Restoring" in sure-infra's README.
2. **Copy the sheet to the server:**
   ```bash
   scp SURE_Remap_2026_confirmed.xlsx debian@100.72.0.35:/home/debian/sure/prod/
   ssh debian@100.72.0.35
   cd /home/debian/sure/prod
   ```
3. **Deploy:** merge into `main`. The GitHub action pulls the images, restarts the
   stack and runs `migrate` (adds the `archived` field, `0064_question_archived`).
   Wait until it finished. **Time T0.** The action starts the new containers before
   `migrate`, and prod has 24 migrations to catch up since June, so expect errors in
   Sentry for that minute.
4. **Dry run** (saves nothing):
   ```bash
   # the container is read-only, /tmp is a tmpfs: stream the file in
   docker compose exec -T web sh -c "cat > /tmp/remap.xlsx" < SURE_Remap_2026_confirmed.xlsx
   docker compose exec -T web python manage.py remap_questionnaire apply /tmp/remap.xlsx \
     | tee remap-dry-run.txt
   ```
   It has to end with `Dry run, nothing was saved.` and must not show `WARNING`
   lines. Compare it with the dry run of the rehearsal. If it fails with
   "The sheet cannot be applied", fix the listed rows (see "Before the day", step 2)
   and run it again.
5. **Commit:**
   ```bash
   docker compose exec -T web python manage.py remap_questionnaire apply /tmp/remap.xlsx --commit \
     | tee remap-commit.txt
   ```
   It ends with `Saved.` **Time T1.** If it fails, the transaction is rolled back
   and nothing changed.
6. **Check that there is nothing left to recode:**
   ```bash
   docker compose exec -T web python manage.py remap_questionnaire template /tmp/after.xlsx
   docker compose exec -T web python manage.py remap_questionnaire apply /tmp/after.xlsx \
     | grep -c -- "->"
   ```
   The count has to be `0`.

## Checks afterwards

In the admin:

- **Questionnaires → Export as Excel** (VCT and Outreach) and compare with the
  codebook: codes and option codes, and no `_2026A` questions.
- **Test visit** at a test location, in VCT and in Outreach:
  - fill in the questionnaire, e.g. gender "Woman" and sex "Female", check in the
    admin that the answers are stored as `1`
  - consultant view: the lab order prefills birth year and gender
  - a report form fills in the gender
  - close the visit with a reminder (e.g. 2 weeks) and check that the reminder is
    scheduled
- **Visit export** for the day of the test visit: columns are called `GENDER_codes`,
  `CONSULTANT_reminder_codes`, ….
- celery and web logs show no errors since T0.

### Open sessions

The browser sends option codes. Someone who opened the questionnaire before T1 and
submits after T1 sends the old codes, which now mean something else (e.g. gender 1
was Man, now Woman). The same goes for consultants with an open visit. Answers
submitted between T0 and T1 are not a problem: they are stored with the old codes
and recoded by the commit, as long as the commit started after them.

List the visits to check by hand, with T1 in Swiss time:

```bash
docker compose exec -T web python manage.py shell -c "
import datetime as dt
from django.utils import timezone
from sure.models import ClientAnswer, ConsultantAnswer
t1 = timezone.make_aware(dt.datetime(2026, 12, 31, 22, 0))  # T1
for model in (ClientAnswer, ConsultantAnswer):
    late = model.objects.filter(
        created_at__gte=t1, created_at__lt=t1 + dt.timedelta(hours=6), visit__created_at__lt=t1
    )
    print(model.__name__, sorted(set(late.values_list('visit__case__id', flat=True))))
"
```

Visits created before T1 with answers after T1 may hold old codes. Check them with
the consultant or the client, or correct them in the admin.

## Rollback

- **Before the commit:** nothing to do. The dry run saves nothing.
- **Commit fails:** the transaction is rolled back, the data is unchanged. The app
  already uses the new names, so fix the sheet and commit soon. Reverting the merge
  on `main` alone is **not** a way back: prod skips from June to this release, and
  `tenants/0030_hash_api_tokens` drops the plain API tokens, which the old code still
  reads. Going back to the old code needs the backup from step 1.
- **After the commit:** there is no automatic way back. The old codes are not stored
  anywhere else, and merged codes cannot be told apart. Either
  - fix forward with another sheet (`template`, change the codes, `apply`), or
  - restore the backup from step 1 and revert the merge on `main`. This loses
    everything recorded since the backup, so it is only an option shortly after.

## After the switch

- Keep `SURE_Remap_2026_confirmed.xlsx`, `remap-dry-run.txt` and `remap-commit.txt`
  with the project documents. They are the record of which old code became which
  new one.
- Send AHS the points to fix in their codebook (variant columns, formats, the
  duplicate option 0 in `HIVNEG_PROTECTION_2026`, 3_04 used twice, missing Exclusive
  flags, opt-in for centres).
- Codebook, as agreed with AHS on 11 Dec 2026: a comment on `PARTNERSGENDER_2026`,
  `PRACTICES_2026` and `SUFORM_2026` about the wording change on 1 June, a general
  note that 2026 data is to be read with care as the first year of SURE, and the
  other statements coded 0 listed under 0 in "Fixed Codes".
- The questionnaire export of prod after the switch, compared with the codebook
  (11 Dec 2026): every code and option code matches; these differences remain, to
  settle with AHS:
  - in the questionnaires, not in the codebook: `SYPHILIS` and `CONSULTANT_remarks`
    (both), `CONSULTANT_hiv48h` and `CONSULTANT_syphilis` (Outreach)
  - in the codebook, not asked: `HEALTHINSURANCE`, `SUSATISFACTION_2026` and
    `CONSULTANT_questionnaire` in Outreach; option 0 "None of the above" in
    `CONSULTANT_topics_2026` and `CONSULTANT_measures_2026` (both), option 10
    "Referral to another service" in `CONSULTANT_measures_2026` (both); Outreach
    topics offers only 1, 2, 4, 10 and 96. New options can be added in the admin,
    their codes have no answers yet.
  - `CONSULTANT_tags` is the visit's `tags` column in the visit export, not a question
  - text: Outreach `PARTNERSMEETING_2026` 3 says "LGBTQ+ community centre", the
    codebook "LGBTQ+ centre"
- Done 11 Dec 2026: the visit export has a codebook sheet per questionnaire (#158).
- `BIRTHCOUNTRY` stored the placeholder "Please select:" as the answer text when no
  country was chosen (one option, code 1, the country is the text). On 11 Dec 2026,
  969 of 24,109 answers held it, the first from 3 Jan 2026; in the visit export they
  look like an answer (code 1) but are missing (99). Not caused by the recode.
  Fixed for new answers on 11 Dec 2026 (#157). **Open:** agree with AHS whether the
  stored ones are cleaned up (deleting those answers makes them export as 99).
- Fix the typos in the questionnaire texts in the admin ("collegue", "Gender
  idenity"). Text changes are fine, but codes of answered options must not be changed
  in the admin any more: a change of meaning gets a new code.
- gunicorn on prod logs a control server error at every start, because the container
  is read-only. Point its control socket to the tmpfs `/tmp` or turn it off in the
  `command` of `/home/debian/sure/prod/docker-compose.yml`. Staging runs granian and
  does not have it.

## 2027 questionnaires

`SURE_Questions_in_all_languages_2027-01-01.xlsx` (AHS, in `docs/remap-2026/`)
describes the client questionnaires for 2027 in three variants side by side: VCT,
OutreachMSM and APIS. `manage.py import_codebook` creates one questionnaire per
variant from it (`sure/codebook_import.py` describes the layout). Without
`--commit` it only reports what it would create; with it, everything is created in
one transaction.

```bash
# the container is read-only, /tmp is a tmpfs: stream the file in (again after every deploy)
docker compose exec -T web sh -c "cat > /tmp/q2027.xlsx" < SURE_Questions_in_all_languages_2027-01-01.xlsx
docker compose exec -T web python manage.py import_codebook /tmp/q2027.xlsx \
  --variant VCT --name "VCT 2027" --consultant-from <questionnaire ID> \
  --location <location ID> [--location …] [--commit]
```

- The workbook has no consultant questions; `--consultant-from` copies them from an
  existing questionnaire. There is no APIS questionnaire yet, staging copies VCT's.
- The country lists are copied from the existing `BIRTHCOUNTRY` option
  (`--list-from`); the lists have the same order in every language.
- A new questionnaire comes last in the list consultants choose from when they
  create a case, the default stays the same.
- Conditions on the entry of a list ("RESIDENCECOUNTRY = Switzerland") and several
  conditions together (AND) are `ClientQuestionCondition`s (#161, migration 0065):
  edited in the admin on the client question under "Conditions", evaluated in the
  client form, the recap, the consultant view and the visit export. A question whose
  condition refers to an unanswered question is not shown, also for "≠".

### Staging (11 Dec 2026)

Imported with the release of #161 (`6c3174cc`): VCT 2027 (ID 15, consultant questions
from VCT Form), OutreachMSM 2027 (16, from Outreach gbMSM), APIS 2027 (17, from VCT
Form), each for all four staging locations. 47, 34 and 32 client questions; the
conditions of `IMMIGRATIONYEAR`, `EMIGRATIONYEAR`, `POSTCODE_4` and `POSTCODE_5`
were checked in the browser. A first import without these conditions was deleted.

### Open points for AHS before prod

The import warns about these, they are imported as the workbook says:

- `HIVNEG_PROTECTION_2027` and `PREP_SIDEEFFECTS` are "Single choice", but their
  text says "Multiple answers possible" and they have an "Exclusive" option
- `HEALTHCAREACCESS_REASON` (APIS) is "Single choice", but says "Multiple answers
  possible"
- `PARTNERSMEETING_2027` 2 still has the typo "collegue"
- the consultant questions of APIS, if APIS should differ from VCT

### Prod, later

Merging `dev` into `main` brings migration 0065 and the importer to prod; it changes
nothing in the existing questionnaires. Import on prod only after AHS settled the
points above: stream the workbook in, dry run per variant, check the report, then
`--commit` with the test location "1-d/o Teststelle" first.
