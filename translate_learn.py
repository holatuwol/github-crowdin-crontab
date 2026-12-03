#!/usr/bin/env python

import binascii

from bs4 import BeautifulSoup
import collections
from concurrent.futures import ThreadPoolExecutor, as_completed
from crowdin import (
    crowdin_download_translations,
    crowdin_upload_sources,
    extract_crowdin_translation,
    pre_translate,
)
from crowdin_util import (
    crowdin_request,
    get_directory,
    get_repository,
    get_repository_state,
)
import datetime
from dotenv import load_dotenv
from html.parser import HTMLParser
import json
import logging
import os
import requests
from session import session
from session import save_session
import sys

batch_size = 200

# Exit code used by check_outdated_articles to tell translate_learn.sh that
# there is nothing left to translate.

NOTHING_TO_TRANSLATE_EXIT_CODE = 3

disclaimer = {
    "ja-JP": 'ご覧のページは、お客様の利便性のために一部機械翻訳されています。また、ドキュメントは頻繁に更新が加えられており、翻訳は未完成の部分が含まれることをご了承ください。最新情報は都度公開されておりますため、必ず英語版をご参照ください。翻訳に問題がある場合は、 <a href="mailto:support-content-jp@liferay.com">こちら</a> までご連絡ください。'
}

env = load_dotenv()

learn_domain = os.getenv("learn_domain")
client_id = os.getenv("client_id")
client_secret = os.getenv("client_secret")
learn_group_id = os.getenv("learn_group_id")
learn_scratch_dir = os.getenv("learn_scratch_dir")
s3_bucket = os.getenv("S3_BUCKET")
aws_profile = os.getenv("AWS_PROFILE")

learn_url = (
    f"http://{learn_domain}"
    if learn_domain.find("localhost") != -1
    else f"https://{learn_domain}"
)

access_token = None
access_token_expires = None
use_i18n_put_for_update = True

def authorize():
    global access_token, access_token_expires, client_id, client_secret

    if access_token is not None and access_token_expires is not None and datetime.datetime.now() < access_token_expires:
        return {
            "Accept": "application/json",
            "Authorization": f"Bearer {access_token}",
            "User-Agent": "translate_learn.py",
        }
    
    if client_id is None or client_id == '' or client_secret is None or client_secret == '':
        return {
            "Accept": "application/json",
            "User-Agent": "translate_learn.py",
        }

    params = {
        "client_id": client_id,
        "client_secret": client_secret,
        "grant_type": "client_credentials",
    }

    r = session.post(
        f"{learn_url}/o/oauth2/token",
        data=params,
        headers={"User-Agent": "translate_learn.py"},
    )

    logging.info(f"POST {learn_url}/o/oauth2/token ({r.status_code})")

    response_json = r.json()

    access_token = response_json["access_token"]
    access_token_expires = datetime.datetime.now() + datetime.timedelta(
        seconds=response_json["expires_in"]
    )

    return {
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
        "User-Agent": "translate_learn.py",
    }


def copy_crowdin_to_local(source_language, target_language):
    repository = get_repository(learn_domain)

    _, file_info = get_repository_state(repository, target_language[:2])

    old_dir = os.getcwd()
    os.chdir(learn_scratch_dir)

    export_file_name = crowdin_download_translations(
        repository,
        source_language[:2],
        target_language[:2],
        file_info,
    )

    extract_crowdin_translation(
        repository, export_file_name, source_language[:2], target_language[:2]
    )

    os.chdir(old_dir)


def fix_content(content):
    for bad_ch in ['‘', '’', '&rsquo;']:
        content = content.replace(bad_ch, '\'')

    for bad_ch in ['“', '”', '&ldquo;', '&rdquo;']:
        content = content.replace(bad_ch, '"')

    return content

def copy_learn_to_local(language):
    copy_learn_web_content_to_local(language)


def copy_learn_knowledge_articles_to_local(language):
    language_folder = "%s/%s/knowledge_articles" % (learn_scratch_dir, language[:2])
    os.makedirs(language_folder, exist_ok=True)

    last_search_time = "1970-01-01T00:00:00Z"

    timestamp_file = "%s/.timestamp" % language_folder

    if os.path.exists(timestamp_file):
        with open(timestamp_file, "r", encoding="utf-8") as f:
            last_search_time = f.read()

    get_articles_url = f"{learn_url}/o/c/p2s3knowledgearticles/"

    params = {
        "fields": "id,content,title,dateModified",
        "filter": f"dateModified gt {last_search_time}"
    }

    new_articles = make_headless_list_request(get_articles_url, language, params)

    logging.info(f"{len(new_articles)} articles modified since {last_search_time}")

    for article in new_articles:
        with open(
            "%s/%s.json" % (language_folder, article["id"]), "w", encoding="utf-8"
        ) as f:
            json.dump(article, f)

        content = article['content']

        with open(
            "%s/%s.html" % (language_folder, article["id"]), "w", encoding="utf-8"
        ) as f:
            f.write(fix_content(content))

    last_search_time = max([article["dateModified"] for article in new_articles])

    with open(timestamp_file, "w", encoding="utf-8") as f:
        f.write(last_search_time)


def copy_learn_web_content_to_local(language):
    language_folder = "%s/%s/web_content" % (learn_scratch_dir, language[:2])
    os.makedirs(language_folder, exist_ok=True)

    last_search_time = "1970-01-01T00:00:00Z"

    timestamp_file = "%s/.timestamp" % language_folder

    if os.path.exists(timestamp_file):
        with open(timestamp_file, "r", encoding="utf-8") as f:
            last_search_time = f.read()

    get_articles_url = f"{learn_url}/o/headless-delivery/v1.0/sites/{learn_group_id}/structured-contents"

    params = {"flatten": "true", "filter": f"dateModified ge {last_search_time}"}

    new_articles = make_headless_list_request(get_articles_url, language, params)

    logging.info(f"{len(new_articles)} articles modified since {last_search_time}")

    for article in new_articles:
        fields = article["contentFields"]
        content_fields = [field for field in fields if field["name"] == "content"]

        if len(content_fields) == 0:
            continue

        del article["actions"]

        with open(
            "%s/%s.json" % (language_folder, article["id"]), "w", encoding="utf-8"
        ) as f:
            json.dump(article, f)

        content = content_fields[0]["contentFieldValue"]["data"]

        with open(
            "%s/%s.html" % (language_folder, article["id"]), "w", encoding="utf-8"
        ) as f:
            f.write(fix_content(content))

    last_search_time = max([article["dateModified"] for article in new_articles])

    with open(timestamp_file, "w", encoding="utf-8") as f:
        f.write(last_search_time)


def copy_local_to_crowdin(source_language, target_language):
    repository = get_repository(learn_domain)

    outdated_web_content_articles = check_outdated_articles(source_language, 'web_content')
    language_folder = "%s/%s/%s" % (learn_scratch_dir, source_language[:2], 'web_content')

    old_dir = os.getcwd()
    os.chdir("%s/%s" % (learn_scratch_dir, source_language[:2]))

    crowdin_directory = get_directory(repository, "", False)

    if crowdin_directory is not None:
        delete_url = "/projects/%s/directories/%s" % (
            repository.project_id,
            crowdin_directory["id"],
        )

        logging.info("Deleting directory containing past translations (this takes awhile)")

        status_code, response_data = crowdin_request(delete_url, "DELETE")

        logging.error(status_code)
        logging.error(response_data)

    if len(outdated_web_content_articles) == 0:
        return False

    crowdin_upload_sources(
        repository, source_language[:2], target_language[:2], outdated_web_content_articles[:batch_size]
    )

    os.chdir(old_dir)

    return True


def load_web_content_titles(source_language, target_language):
    web_content_titles = {}

    source_folder = "%s/web_content" % source_language[:2]
    target_folder = "%s/web_content" % target_language[:2]

    for html_file_name in [x for x in os.listdir(target_folder) if x[-5:] == ".html"]:
        article_id = html_file_name[:-5]

        json_file = "%s/%s.json" % (source_folder, article_id)
        html_file = "%s/%s" % (target_folder, html_file_name)

        with open(json_file, "r", encoding="utf-8") as f:
            source_data = json.load(f)

        target_title = source_data["title"]
        friendly_url = "/w/%s" % source_data["friendlyUrlPath"]

        with open(html_file, "r", encoding="utf-8") as f:
            target_content = f.read()

        target_document = BeautifulSoup(target_content, features="html.parser")

        h1_element = target_document.find(lambda x: x.name.lower() == "h1")
        if h1_element is not None:
            target_title = h1_element.getText()

        web_content_titles[friendly_url] = target_title

    return web_content_titles


def copy_local_to_learn(source_language, target_language):
    logging.info("Performing action copy_local_to_learn")
    outdated_web_content_articles = check_outdated_articles(target_language, 'web_content')

    old_dir = os.getcwd()
    os.chdir(learn_scratch_dir)

    web_content_titles = load_web_content_titles(source_language, target_language)

    if len(outdated_web_content_articles) > 0:
        article_ids = [
            html_file[html_file.rfind("/") + 1 : -5] for html_file in outdated_web_content_articles
        ]

        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [
                executor.submit(publish_translated_web_content_article, article_id, source_language, target_language, web_content_titles)
                for article_id in article_ids
            ]
            for future in as_completed(futures):
                future.result()

    os.chdir(old_dir)


def get_code_blocks(html_file):
    with open(html_file, "r", encoding="utf-8") as f:
        document = BeautifulSoup(f.read(), features="html.parser")

    # Skip code elements nested inside pre elements, since the pre element
    # already covers their text. Whitespace is collapsed, so that spacing
    # changes from the Crowdin round trip are not reported.

    return [
        " ".join(element.get_text().split())
        for element in document.find_all(["pre", "code"])
        if element.name == "pre" or element.find_parent("pre") is None
    ]


# Elements that never have a closing tag

void_elements = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "param", "source", "track", "wbr",
}


class TagBalanceParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.open_tags = []
        self.issues = []

    def handle_starttag(self, tag, attrs):
        if tag not in void_elements:
            self.open_tags.append((tag, self.getpos()))

    def handle_endtag(self, tag):
        if tag in void_elements:
            return

        if len(self.open_tags) > 0 and self.open_tags[-1][0] == tag:
            self.open_tags.pop()
            return

        if tag not in [open_tag for open_tag, _ in self.open_tags]:
            self.issues.append(("unexpected </%s>" % tag, self.getpos()))
            return

        while self.open_tags[-1][0] != tag:
            open_tag, position = self.open_tags.pop()
            self.issues.append(("unclosed <%s>" % open_tag, position))

        self.open_tags.pop()


def get_tag_issues(html_file):
    parser = TagBalanceParser()

    with open(html_file, "r", encoding="utf-8") as f:
        parser.feed(f.read())

    parser.close()

    return parser.issues + [
        ("unclosed <%s>" % open_tag, position) for open_tag, position in parser.open_tags
    ]


def check_translations(source_language, target_language):
    # Sweeps through every translation already downloaded from Crowdin and
    # reports any with unbalanced tags, or whose code and pre blocks do not
    # match the source article, which usually means that the code was
    # machine translated.

    source_folder = "%s/%s/web_content" % (learn_scratch_dir, source_language)
    target_folder = "%s/%s/web_content" % (learn_scratch_dir, target_language)

    html_file_names = sorted(
        x
        for x in os.listdir(target_folder)
        if x[-5:] == ".html" and os.path.exists("%s/%s" % (source_folder, x))
    )

    unbalanced_count = 0
    mismatched_count = 0

    for html_file_name in html_file_names:
        source_file = "%s/%s" % (source_folder, html_file_name)
        target_file = "%s/%s" % (target_folder, html_file_name)

        # Some source articles already have unbalanced tags, so only report
        # the issues that the translation added.

        source_issues = collections.Counter(
            issue for issue, _ in get_tag_issues(source_file)
        )

        target_issues = []

        for issue, position in get_tag_issues(target_file):
            if source_issues[issue] > 0:
                source_issues[issue] = source_issues[issue] - 1
            else:
                target_issues.append((issue, position))

        if len(target_issues) > 0:
            unbalanced_count = unbalanced_count + 1

            logging.warning("Unbalanced tags in %s" % target_file)

            for issue, (line, column) in target_issues:
                logging.warning("  line %d, column %d: %s" % (line, column + 1, issue))

        source_blocks = get_code_blocks(source_file)
        target_blocks = get_code_blocks(target_file)

        if source_blocks == target_blocks:
            continue

        mismatched_count = mismatched_count + 1

        logging.warning("Code blocks do not match for %s" % target_file)

        if len(source_blocks) != len(target_blocks):
            logging.warning(
                "  %d code blocks in the source, %d in the translation"
                % (len(source_blocks), len(target_blocks))
            )

        for source_block, target_block in zip(source_blocks, target_blocks):
            if source_block != target_block:
                logging.warning("  source:      %s" % source_block[:200])
                logging.warning("  translation: %s" % target_block[:200])

                if len(source_blocks) != len(target_blocks):
                    break

    logging.info(
        "%d out of %d translations have unbalanced tags"
        % (unbalanced_count, len(html_file_names))
    )

    logging.info(
        "%d out of %d translations have code blocks that do not match the source"
        % (mismatched_count, len(html_file_names))
    )

    return unbalanced_count == 0 and mismatched_count == 0


# Manual fixes to translations are uploaded to S3 with upload_fixes, and then
# applied by the next sync_and_translate run with apply_fixes, so that they are
# published to learn without needing to replace the whole backup. Each fix
# records the hash of the article it was made against, so that a fix made
# against an older copy of the article does not undo a newer translation.

def get_s3_client():
    import botocore.session

    return botocore.session.Session(profile=aws_profile or None).create_client("s3")


def get_fixes_prefix():
    return "translate-learn/fixes/%s/" % learn_domain


def get_local_fixes(target_language):
    # Returns every published article that was changed locally and not yet
    # uploaded with upload_fixes, as (html_file, base_hash, content, new_hash).

    target_folder = "%s/%s/web_content" % (learn_scratch_dir, target_language[:2])
    local_fixes = []

    for html_file_name in sorted(x for x in os.listdir(target_folder) if x[-5:] == ".html"):
        html_file = "%s/%s" % (target_folder, html_file_name)
        hash_file = "%s.crc32" % html_file

        # Without a hash, the article was never published, so there is
        # nothing to say which version the fix was made against.

        if not os.path.exists(hash_file):
            continue

        with open(hash_file, "r", encoding="utf-8") as f:
            base_hash = f.read()

        with open(html_file, "rb") as f:
            content = f.read()

        new_hash = str(binascii.crc32(content))

        if base_hash != new_hash:
            local_fixes.append((html_file, base_hash, content, new_hash))

    return local_fixes


def upload_fixes(target_language):
    client = get_s3_client()
    local_fixes = get_local_fixes(target_language)

    for html_file, base_hash, content, new_hash in local_fixes:
        client.put_object(
            Bucket=s3_bucket,
            Key=get_fixes_prefix() + os.path.basename(html_file),
            Body=content,
            ContentType="text/html; charset=utf-8",
            Metadata={"base-crc32": base_hash},
        )

        # Treat the uploaded version as the new base, so that the fix is not
        # uploaded again, and so that a later fix to the same article is
        # checked against this one.

        with open("%s.crc32" % html_file, "w", encoding="utf-8") as f:
            f.write(new_hash)

        logging.info("Uploaded fix for %s" % html_file)

    logging.info("Uploaded %d fixes" % len(local_fixes))


def check_local_fixes(target_language):
    local_fixes = get_local_fixes(target_language)

    for html_file, _, _, _ in local_fixes:
        logging.warning("Changed locally but not uploaded: %s" % html_file)

    return len(local_fixes) == 0


def delete_fix(client, key, etag):
    import botocore.exceptions

    # Only delete the fix if it was not uploaded again while it was being
    # applied, so that the newer upload is applied by the next run.

    try:
        client.delete_object(Bucket=s3_bucket, Key=key, IfMatch=etag)
    except botocore.exceptions.ClientError as e:
        if e.response["Error"]["Code"] != "PreconditionFailed":
            raise

        logging.info("Fix %s was uploaded again, leaving it for the next run" % key)


def apply_fixes(target_language):
    target_folder = "%s/%s/web_content" % (learn_scratch_dir, target_language[:2])
    client = get_s3_client()
    prefix = get_fixes_prefix()

    keys = [
        item["Key"]
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=s3_bucket, Prefix=prefix)
        for item in page.get("Contents", [])
    ]

    logging.info("%d fixes to apply" % len(keys))

    for key in keys:
        html_file_name = key[len(prefix):]
        html_file = "%s/%s" % (target_folder, html_file_name)

        if html_file_name.find("/") != -1 or html_file_name[-5:] != ".html" or not os.path.exists(html_file):
            logging.warning("Ignoring fix %s, which does not match a translated article" % key)
            continue

        response = client.get_object(Bucket=s3_bucket, Key=key)
        content = response["Body"].read()
        etag = response["ETag"]
        base_hash = response["Metadata"].get("base-crc32")

        with open(html_file, "rb") as f:
            current_content = f.read()

        if current_content == content:
            logging.info("Fix for %s was already applied" % html_file)
        elif base_hash is not None and base_hash != str(binascii.crc32(current_content)):
            logging.warning(
                "Discarding fix for %s, because the article changed after the fix was made. "
                "Load the latest backup and make the fix again." % html_file
            )
        else:
            if base_hash is None:
                logging.warning("Fix %s has no base hash, applying it without checking" % key)

            with open(html_file, "wb") as f:
                f.write(content)

            logging.info("Applied fix for %s" % html_file)

        delete_fix(client, key, etag)


def check_outdated_articles(language, subfolder):
    language_folder = "%s/%s/%s" % (learn_scratch_dir, language[:2], subfolder)
    outdated_articles = []

    if not os.path.exists(language_folder):
        logging.info(f"{len(outdated_articles)} out of date files")

        return outdated_articles

    for html_file_name in [x for x in os.listdir(language_folder) if x[-5:] == ".html"]:
        if learn_domain.find("localhost") != -1:
            outdated_articles.append(os.path.join(subfolder, html_file_name))
            continue

        html_file = "%s/%s" % (language_folder, html_file_name)
        hash_file = "%s.crc32" % html_file

        if not os.path.exists(hash_file):
            logging.info('missing hash %s' % hash_file)
            outdated_articles.append(os.path.join(subfolder, html_file_name))
            continue

        with open(hash_file, "r", encoding="utf-8") as f:
            old_hash = f.read()

        with open(html_file, "rb") as f:
            new_hash = str(binascii.crc32(f.read()))

        if old_hash != new_hash:
            logging.info('mismatched hash %s (%s != %s)' % (hash_file, old_hash, new_hash))
            outdated_articles.append(os.path.join(subfolder, html_file_name))
            continue

    logging.info(f"{len(outdated_articles)} out of date files")

    return outdated_articles


def make_headless_list_request(url, accept_language, initial_params):
    params = initial_params.copy()

    params["page"] = 1
    params["pageSize"] = 100
    params["sort"] = "dateModified"

    status_code, response_json = make_headless_request(
        url, "GET", accept_language, params
    )

    items = response_json["items"]
    page_number = 1

    while len(items) < response_json["totalCount"]:
        page_number = page_number + 1

        params["page"] = page_number
        logging.info(
            f'{url} ({(page_number - 1) * 100} of {response_json["totalCount"]} results already seen)'
        )

        status_code, response_json = make_headless_request(
            url, "GET", accept_language, params
        )

        items.extend(response_json["items"])

        params["page"] = page_number

    return items


def make_headless_request(url, method, accept_language, data):
    headless_headers = authorize()
    headless_headers["Accept-Language"] = accept_language

    if method == "GET":
        r = session.get(url, params=data, headers=headless_headers)
    elif method == "PATCH":
        r = requests.patch(url, json=data, headers=headless_headers)
    elif method == "PUT":
        r = requests.put(url, json=data, headers=headless_headers)
    else:
        raise Exception("Unrecognized method: %s" % method)

    logging.info(f"{method} {url} ({r.status_code})")

    try:
        return r.status_code, r.json()
    except:
        return r.status_code, r.text


def fix_styles(html_content):
    return html_content.replace("<em>", "<strong>").replace("</em>", "</strong>")


def publish_translated_web_content_article(article_id, source_language, target_language, web_content_titles):
    html_file = "%s/web_content/%s.html" % (target_language[:2], article_id)

    with open(html_file, "r", encoding="utf-8") as f:
        html_content = f.read()

    update_content = fix_styles(html_content)

    if target_language in disclaimer:
        update_content = '<div class="adm-block adm-note">%s</div>%s' % (
            disclaimer[target_language],
            html_content,
        )

    method, params = get_update_params(
        article_id, source_language, target_language, update_content, web_content_titles
    )

    json_file = "%s/web_content/%s.html.json" % (target_language[:2], article_id)

    with open(json_file, "w", encoding="utf-8") as f:
        json.dump(params, f)

    if method == 'SKIP':
        with open("%s.error" % html_file, "w", encoding="utf-8") as f:
            f.write(str(binascii.crc32(html_content.encode("utf-8"))))
        with open("%s.crc32" % html_file, "w", encoding="utf-8") as f:
            f.write(str(binascii.crc32(html_content.encode("utf-8"))))
        return

    if method is None:
        return

    status_code, response_data = make_headless_request(
        f"{learn_url}/o/headless-delivery/v1.0/structured-contents/{article_id}",
        method,
        target_language,
        params,
    )

    if status_code == 200:
        if learn_domain.find("localhost") == -1:
            with open("%s.crc32" % html_file, "w", encoding="utf-8") as f:
                f.write(str(binascii.crc32(html_content.encode("utf-8"))))
    else:
        logging.info(
            "failed to publish %s (status code: %d, data: %s)"
            % (html_file, status_code, json.dumps(response_data))
        )

        if status_code == 500:
            with open("%s.error" % html_file, "w", encoding="utf-8") as f:
                f.write(str(binascii.crc32(html_content.encode("utf-8"))))
            with open("%s.crc32" % html_file, "w", encoding="utf-8") as f:
                f.write(str(binascii.crc32(html_content.encode("utf-8"))))

def get_translated_title(item, web_content_titles):
    if "url" not in item:
        return item

    url = item["url"]
    title = web_content_titles[url] if url in web_content_titles else item["title"]

    return {
        "url": url,
        "title": title,
    }


def get_content_field_data(field, update_content, web_content_titles):
    if field["name"] == "content":
        return update_content
    
    data = field["contentFieldValue"]["data"]

    if data is None or len(data) == 0:
        return data

    if field["name"] == "navigation":
        navigation = json.loads(data)
        return json.dumps({
            "self": get_translated_title(navigation["self"], web_content_titles),
            "parent": get_translated_title(navigation["parent"], web_content_titles),
            "siblings": [get_translated_title(sibling, web_content_titles) for sibling in navigation["siblings"]],
            "children": [get_translated_title(child, web_content_titles) for child in navigation["children"]],
            "breadcrumb": [get_translated_title(crumb, web_content_titles) for crumb in navigation["breadcrumb"]],
        })

    return data


def get_update_params(article_id, source_language, target_language, update_content, web_content_titles):
    status_code, source_data = make_headless_request(
        f"{learn_url}/o/headless-delivery/v1.0/structured-contents/{article_id}",
        "GET",
        source_language,
        {},
    )

    if status_code == 404:
        return 'SKIP', None

    if status_code != 200:
        return None, None

    available_languages = source_data["availableLanguages"]
    friendly_url = "/w/%s" % source_data["friendlyUrlPath"]
    update_title = web_content_titles[friendly_url]

    params = {
        key: value for key, value in source_data.items()
            if key in ["contentStructureId", "friendlyUrlPath", "customFields", "description"]
    }

    params["title"] = update_title

    params["contentFields"] = [
        {
            "name": field["name"],
            "contentFieldValue": {
                "data": get_content_field_data(field, update_content, web_content_titles)
            },
        }
        for field in source_data["contentFields"]
    ]

    if target_language not in available_languages:
        params["availableLanguages"] = available_languages + [target_language]
    else:
        params["availableLanguages"] = available_languages

    return "PUT", params

def translate_learn_on_crowdin(source_language, target_language, passes=None):
    repository = get_repository(learn_domain)

    old_dir = os.getcwd()
    os.chdir("%s/%s" % (learn_scratch_dir, source_language[:2]))

    pre_translate(repository, source_language[:2], target_language[:2], passes)

    os.chdir(old_dir)


if __name__ == "__main__":
    exit_code = 0

    try:
        actions = set(sys.argv[1:])
        logging.info(actions)

        if "check_outdated_articles" in actions:
            logging.info("Performing action check_outdated_articles")
            if len(check_outdated_articles("en-US", "web_content")) == 0:
                exit_code = NOTHING_TO_TRANSLATE_EXIT_CODE

        if "sanity_check" in actions:
            logging.info("Performing action sanity_check")
            if not check_translations("en", "ja"):
                exit_code = 1

        if "upload_fixes" in actions:
            logging.info("Performing action upload_fixes")
            upload_fixes("ja-JP")

        if "check_local_fixes" in actions:
            logging.info("Performing action check_local_fixes")
            if not check_local_fixes("ja-JP"):
                exit_code = 1

        if "apply_fixes" in actions:
            logging.info("Performing action apply_fixes")
            apply_fixes("ja-JP")

        if "copy_learn_to_local" in actions:
            logging.info("Performing action copy_learn_to_local")
            copy_learn_to_local("en-US")

        if "copy_local_to_crowdin" in actions:
            logging.info("Performing action copy_local_to_crowdin")
            copy_local_to_crowdin("en-US", "ja-JP")

        machine_translate_actions = {
            "machine_translate_tm": ["translation memory"],
            "machine_translate_google": ["Google"],
            "machine_translate_deepl": ["DeepL"],
            "machine_translate_all": ["translation memory", "Google", "DeepL"],
            "translate_learn_on_crowdin": ["translation memory", "Google", "DeepL"],
        }

        for action, passes in machine_translate_actions.items():
            if action in actions:
                logging.info("Performing action %s" % action)
                translate_learn_on_crowdin("en-US", "ja-JP", passes)

        if "copy_crowdin_to_local" in actions:
            logging.info("Performing action copy_crowdin_to_local")
            copy_crowdin_to_local("en-US", "ja-JP")

        if "copy_local_to_learn" in actions:
            logging.info("Performing action copy_local_to_learn")
            copy_local_to_learn("en-US", "ja-JP")
    finally:
        save_session()

    sys.exit(exit_code)
