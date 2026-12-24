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

### Third release (23 Dec 2026, 22:54)

Release PR #167 (`6b8d65bb`) brought #159, #161, #162, #163, #164 and #166 to prod:
the codebook importer, conditions on list entries and on several questions
(`ClientQuestionCondition`), the country list sorted per language with Switzerland
first, input masks for four- and five-digit numbers, and AHS's feedback. The
feedback changes were:

- a preview of the reminder SMS on the location
- "Generate Batch" for tenant admins, in the sidebar; "Tenants" and "API Tokens" are
  only under "All Applications" now
- the answers of questions that a changed answer hides are removed
- the privacy title is no longer shown twice
- the Du-form on the hospital final page

Migrations: `sure/0065` (the table of the conditions), `sure/0066` (help text only)
and `texts/0008`. The last one removed the bold first line from `client-phone-privacy`
in all languages, and set the German `client-done-hospital-message` to "Deine Angaben
wurden übermittelt. Du kannst diese Seite schliessen.". The nightly backup of that
day (01:18 UTC) had run.

Checked on staging before, with `SUF-kk7cvzx` (VCT Form), `SUF-uh2v36a` (Outreach
gbMSM) and `SUF-mameeaj` (VCT 2027, Spital Langstrasse):

- the country list and the input masks
- answers removed along the whole chain HIV negative → PrEP → intake → side effects
  after switching to positive
- the hospital final page and the privacy panel
- the consultant view, the visit export, and the admin as superuser

On prod after the deploy: migrations applied, both texts changed, site and admin
answer, no errors in the log.

`main` had the PrimeVue pin of #165 (4.5.4), `dev` did not (4.5.5 in the lock
file). #168 merged `main` back into `dev`, so staging and prod run the same version.

Earlier that evening (22:09–22:13), prod and staging could not be reached. The
load balancer had been powered off and on from outside, probably by an Infomaniak
maintenance, and Caddy started before Tailscale. Since then a systemd override
makes Caddy wait for Tailscale (sure-infra, "The load balancer", PR #6 there).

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
- **Open:** on prod the Portuguese `client-phone-privacy` is the Spanish text
  ("Utilizamos tus datos personales…"), from before the release of 23 Dec 2026.
  AHS to send the Portuguese text; it is changed in the admin under Text Entries.
- **Open:** the CI job `npm-check` fails since mid-December (it passed on 14 Dec,
  failed on 23 Dec 2026), on `npm audit` advisories for frontend dependencies
  (`semver`, `minimatch` and others). Not caused by a change in SURE; the
  dependencies need an update.
- On staging, "VCT Form" calls the country option "Select from dropdown" and has
  the typo "ch hab keinen penetrativen Sex"; prod's questionnaires do not.

## 2027 questionnaires

AHS's workbook `SURE_Codebook_Questions_in_all_languages_2027.xlsx` (in
`docs/remap-2026/`) describes the questionnaires for 2027 in three variants side by
side: VCT, OutreachMSM and APIS, client and consultant questions, in all six
languages. `manage.py import_codebook` creates one questionnaire per variant from it
(`sure/codebook_import.py` describes the layout). Without `--commit` it only
reports what it would create; with it, everything is created in one transaction.
The first version, `SURE_Questions_in_all_languages_2027-01-01.xlsx`, had no
consultant questions and is only kept for the tests.

```bash
# the container is read-only, /tmp is a tmpfs: stream the file in (again after every deploy)
docker compose exec -T web sh -c "cat > /tmp/q2027.xlsx && sha256sum /tmp/q2027.xlsx" \
  < SURE_Codebook_Questions_in_all_languages_2027.xlsx
docker compose exec -T web python manage.py import_codebook /tmp/q2027.xlsx \
  --variant VCT --name "VCT 2027" [--location <location ID> …] [--commit] < /dev/null
```

- Stream the file in its own `ssh` call, or give every other `docker compose exec`
  in the same call `< /dev/null`. Otherwise an earlier command reads the input and
  the file arrives empty: its checksum is then `e3b0c442…`. Compare it with
  `sha256sum` of the local file.
- Without `--location` the questionnaire is enabled nowhere and no consultant can
  choose it. Locations are added later in the admin, on the questionnaire. The
  importer does not change existing questionnaires.
- `--consultant-from <questionnaire ID>` copies the consultant questions from an
  existing questionnaire, for a workbook without them; not needed for this one.
- The country lists are copied from the existing `BIRTHCOUNTRY` option
  (`--list-from`); the lists have the same order in every language.
- A new questionnaire comes last in the list consultants choose from when they
  create a case, the default stays the same.
- Conditions on the entry of a list ("RESIDENCECOUNTRY = Switzerland") and several
  conditions together (AND) are `ClientQuestionCondition`s (#161, migration 0065):
  edited in the admin on the client question under "Conditions", evaluated in the
  client form, the recap, the consultant view and the visit export. A question whose
  condition refers to an unanswered question is not shown, also for "≠".
- To import a variant again, delete the old questionnaire first (with its cases, on
  staging), otherwise there are two with the same name.

### The corrected workbook (17 Dec 2026)

AHS's corrected version (received twice, as `-1` and `-2`, byte-identical)
settled the open points of the first import:

- `HIVNEG_PROTECTION_2027`, `PREP_SIDEEFFECTS` and `HEALTHCAREACCESS_REASON` are
  "Multiple choice"
- the typo "collegue" is gone
- the consultant questions of all variants are in the workbook

It also changed texts:

- the `SUFORM_2027` options 3 and 4 in all languages; in FR and PT the two had been
  swapped
- "Ketamin" and "Partner:innen" in DE
- "Your health care" as a section title

`SEXUALITY` is no longer asked in APIS, and `GENITALS` is marked "(extra)" per
variant (same result).

AHS's copy had lost the English texts of the eight `HEALTHCAREACCESS_REASON` options
(APIS). They were put back from the previous version, so the repository's copy
differs from AHS's in exactly these eight cells (H189–H196). A test checks them;
tell AHS, so their next version keeps them.

### Staging (23 Dec 2026)

The questionnaires of the first import (18–20, after an earlier 15–17) and their
24 test cases were deleted. The corrected workbook was imported as VCT 2027 (ID
24), OutreachMSM 2027 (25) and APIS 2027 (26), each for all four staging locations
(3, 4, 5, 6):

| Questionnaire | Client questions | Consultant questions | Conditions |
|---|---|---|---|
| VCT 2027 | 47 | 8 | 6 |
| OutreachMSM 2027 | 34 | 8 | 6 |
| APIS 2027 | 31 | 9 | 6 |

There were no warnings from the importer. The only "WARNINGS" in the output are
Django's general system check (`axes.W006`).

### Prod (23 Dec 2026, after the release)

The dry runs gave the same report as on staging, apart from the locations.
Imported **without locations**: VCT 2027 (ID 8), OutreachMSM 2027 (9) and APIS
2027 (10), same numbers as on staging. "VCT" and "Outreach gbqMSM/TSM" are
unchanged.

Next, when 2027 starts: in the admin, add "1-d/o Teststelle" to the questionnaire
and fill in one test form there. Then add the real locations, and decide per
location whether the 2026 questionnaire stays enabled next to it.
