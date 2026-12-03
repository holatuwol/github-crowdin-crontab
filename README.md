## Script prerequisites

Set up a virtual environment

```
python3 -m venv .
source bin/activate
pip install -r requirements.txt
```

## Backup retrieval

```
./translate_learn.sh load_backup
```

`load_backup` does nothing if the local copy already exists. To replace the local copy with the latest backup, for example to pick up the translations published by the scheduled `sync_and_translate`, use:

```
./translate_learn.sh refresh_backup
```

This stops without changing anything if any article was changed locally and not yet uploaded with `upload_fixes`, and keeps the old copy if the download fails.

## Translation process

To sync from learn.liferay.com and run every step from checking for outdated articles through publishing the machine translations back to learn.liferay.com (skipping the sanity check and manual translation), use:

```
./translate_learn.sh sync_and_translate
```

This stops early if there is nothing to translate and stops at the first step that fails. Each run handles a single batch, so schedule it to run again later (for example, an hour later) to pick up the next batch. When it finishes, whether or not a step failed, it stores the backup (the same as `store_backup`) and uploads the log to `s3://${S3_BUCKET}/translate-learn/logs/`.

Every action logs to `translate_learn-YYYYmmdd-HH.log` in the current directory, one file per hour. `sync_and_translate` deletes the local file once it has been uploaded.

### Save the current backup

```
./translate_learn.sh store_backup
```

### Check if we need to translate anything

```
./translate_learn.sh copy_learn_to_local
./translate_learn.sh check_outdated_articles
```

### Upload the latest batch to Crowdin

```
./translate_learn.sh copy_local_to_crowdin
```

### Hide code blocks

```
./translate_learn.sh hide_code_blocks
```

### Machine translate the uploaded batch

Run each pass individually, in this order, checking the results in Crowdin after each one:

```
./translate_learn.sh machine_translate_tm
./translate_learn.sh machine_translate_google
./translate_learn.sh machine_translate_deepl
```

Or run all three sequentially:

```
./translate_learn.sh machine_translate_all
```

Each pass waits for the Crowdin pre-translation to finish, and only targets untranslated strings in files under `learn.liferay.com` that are not yet 100% translated:

1. Translation Memory (perfect matches only)
2. Machine Translation using Google Translate
3. Machine Translation using DeepL Translator

You can watch progress in the log, or in the pre-translation queue: https://crowdin.com/project/liferay-japan-documentation/tools/pre-translation-queue

<details>
<summary>Manual equivalent (if the script fails)</summary>

You can access the page with the Auto-Translate button (https://crowdin.com/project/liferay-japan-documentation) or use the links below to directly access the Auto-Translate pages.

1. Auto-Translate (Translation Memory): https://crowdin.com/project/liferay-japan-documentation#autotranslate=tm
   * Minimum match ratio: Perfect, Target languages: Japanese, Scope: Untranslated strings, Files: learn.liferay.com
2. Auto-Translate (Machine Translation): https://crowdin.com/project/liferay-japan-documentation#autotranslate=mt
   * Translation engine: Google Translate, Target languages: Japanese, Scope: Untranslated strings, Files: learn.liferay.com
3. Auto-Translate (Machine Translation): https://crowdin.com/project/liferay-japan-documentation#autotranslate=mt
   * Translation engine: DeepL Translator, Target languages: Japanese, Scope: Untranslated strings, Files: learn.liferay.com

Wait for each pass to complete before starting the next one.

</details>

### Sanity check the translations

```
./translate_learn.sh sanity_check
```

This sweeps through every translation already downloaded with `copy_crowdin_to_local` and reports:

* Unbalanced tags (for example, a `</a>` that moved before its `<a>`), with the line and column of each one. Problems that the English source already has are not reported.
* Articles whose `<pre>` and `<code>` blocks do not match the English source, which usually means the code was machine translated.

It only reads local files, so it needs no credentials, and it exits with a non-zero code if it finds anything.

### Fix translations locally

To fix problems found by `sanity_check` and have the next scheduled `sync_and_translate` publish them:

1. Start from the latest backup with `./translate_learn.sh refresh_backup`.
2. Run `sanity_check`, edit the reported files under `ja/web_content`, and run `sanity_check` again to confirm.
3. Upload the edited files:

   ```
   ./translate_learn.sh upload_fixes
   ```

   This uploads every published article that you changed to `s3://${S3_BUCKET}/translate-learn/fixes/learn.liferay.com/`, along with the version it was changed from.

The next `sync_and_translate` run applies each fix (`apply_fixes`), deletes it from S3, and publishes it to learn.liferay.com. If the article changed after you made the fix, for example because it was re-translated, the fix is discarded with a warning in the log, so load the latest backup and make the fix again.

### Manually translate anything that was skipped

Check for the files under the `learn.liferay.com` here:

* https://crowdin.com/project/liferay-japan-documentation/ja

You can install the following user script in order to automatically highlight anything that is not 100% translated.

* https://github.com/holatuwol/liferay-faster-deploy/raw/refs/heads/master/userscripts/crowdin.user.js

In order to speed up the manual translation process, use advanced filters:

![](./advanced_filter.png)

This will allow you to limit what's shown in the CrowdIn translation UI to only untranslated strings:

![](./untranslated_only.png)

### Sync state between local and learn.liferay.com
```
./translate_learn.sh copy_crowdin_to_local
./translate_learn.sh copy_local_to_learn
./translate_learn.sh copy_learn_to_local
./translate_learn.sh check_outdated_articles
```