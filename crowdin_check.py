#!/usr/bin/env python

from concurrent.futures import ThreadPoolExecutor
from crowdin_util import (
    crowdin_request,
    get_crowdin_file_info,
    get_repository,
    get_repository_state,
)
from dotenv import load_dotenv
import logging
import os
import sys

from session import save_session

logging.basicConfig(
    format="%(asctime)s %(levelname)-8s %(message)s",
    level=logging.INFO,
    datefmt="%Y-%m-%d %H:%M:%S",
)

# Clear out code translations

env = load_dotenv()

learn_domain = os.getenv("learn_domain")


def hide_code_translations(
    repository, source_language, target_language, file_name, file_metadata
):
    logging.info("Checking auto code translations for file %s" % file_name)

    project_id = repository.project_id
    file_id = file_metadata["id"]

    status_code, response_data = crowdin_request(
        "/projects/%s/strings" % project_id, "GET", {"fileId": file_id}
    )

    for entry in response_data:
        is_hide_translation = (
            entry["data"]["context"].find("/pre") != -1
            or entry["data"]["context"].find("/code") != -1
        )
        was_hidden_translation = entry["data"]["isHidden"]
        string_id = entry["data"]["id"]

        if is_hide_translation == was_hidden_translation:
            continue

        if is_hide_translation:
            set_translation_hidden(repository, project_id, string_id, True)
        else:
            set_translation_hidden(repository, project_id, string_id, False)

    return False


def process_code_translations(
    repository,
    source_language,
    target_language,
    force=False,
):
    file_info = get_crowdin_file_info(repository, target_language)

    futures = []

    with ThreadPoolExecutor(max_workers=5) as executor:
        for file_name, file_metadata in file_info.items():
            if (
                force
                or "id" in file_metadata
                and file_metadata["phrases"] != file_metadata["translated"]
            ):
                futures.append(executor.submit(hide_code_translations, repository, source_language, target_language, file_name, file_metadata))
    
    for future in futures:
        future.result()


def set_translation_hidden(repository, project_id, string_id, is_hidden):
    crowdin_request(
        "/projects/%s/strings/%s" % (project_id, string_id),
        "PATCH",
        [{"op": "replace", "path": "/isHidden", "value": is_hidden}],
    )

if __name__ == "__main__":
    repository = get_repository(learn_domain)

    try:
        if sys.argv[1] == 'hide_code_blocks':
            process_code_translations(repository, 'en', 'ja')
    finally:
        save_session()
