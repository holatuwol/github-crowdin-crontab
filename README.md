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

## Translation process

To sync from learn.liferay.com and run every step from checking for outdated articles through the sanity check, use:

```
./translate_learn.sh sync_and_translate
```

This stops early if there is nothing to translate and stops at the first step that fails. Afterwards, fix anything reported by `sanity_check`, do the manual translation step, and then continue from syncing back to learn.liferay.com.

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

### Sanity check the translations for unbalanced tags

```
./translate_learn.sh sanity_check
```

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