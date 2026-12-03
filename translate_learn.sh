#!/bin/bash

SCRIPT_FOLDER=$(dirname $0)
source ${SCRIPT_FOLDER}/bin/activate

source .op_token

ACTION=$(printf "%s\n" load_backup refresh_backup store_backup retry_errors sync_and_translate upload_fixes apply_fixes check_outdated_articles copy_learn_to_local copy_local_to_crowdin hide_code_blocks machine_translate_tm machine_translate_google machine_translate_deepl machine_translate_all sanity_check copy_crowdin_to_local copy_local_to_learn | fzf --query="${1}" --select-1)

echo "Chose action ${ACTION}"

if [ "" == "${ACTION}" ]; then
	exit 1
fi

scriptforaction() {
	if [ "hide_code_blocks" == "${1}" ]; then
		echo 'crowdin_check.py'
	else
		echo 'translate_learn.py'
	fi
}

SCRIPT="$(scriptforaction "${ACTION}")"

if [ "sync_and_translate" != "${ACTION}" ]; then
	echo "Preparing to execute script ${SCRIPT}"
fi

if [ -z "${S3_BUCKET}" ]; then
	S3_BUCKET=mdang.tokyo
fi

if [ -z "${AWS_PROFILE}" ]; then
	AWS_PROFILE=default
fi

# learn_domain='learn-uat-preprod.lxc.liferay.com.localhost:8088'
# learn_domain='learn-uat.liferay.com'
learn_domain='learn.liferay.com'

loadbackup() {
	if [ -d "${learn_scratch_dir}" ]; then
		return 0
	fi

	mkdir -p "${learn_scratch_parent_dir}"
	aws s3 --profile ${AWS_PROFILE} cp s3://${S3_BUCKET}/translate-learn/${learn_scratch_file} "${learn_scratch_parent_dir}/${learn_scratch_file}.gz" || return $?

	pushd "${learn_scratch_parent_dir}" > /dev/null
	rm -f ${learn_scratch_file}
	gunzip ${learn_scratch_file}.gz && 7z x ${learn_scratch_file}
	local status=$?
	rm -f ${learn_scratch_file} ${learn_scratch_file}.gz
	popd > /dev/null

	return ${status}
}

# Replaces the local copy with the latest backup, for example to pick up the
# translations published by the scheduled sync_and_translate. Refuses to run if
# any article was changed locally and not yet uploaded with upload_fixes.

refreshbackup() {
	local old_scratch_dir="${learn_scratch_dir}.old"

	if [ -d "${learn_scratch_dir}" ]; then
		if ! runaction check_local_fixes; then
			echo 'Some articles were changed locally, run upload_fixes first' | writelog
			return 1
		fi

		rm -rf "${old_scratch_dir}"
		mv "${learn_scratch_dir}" "${old_scratch_dir}"
	fi

	loadbackup
	local status=$?

	# Keep the old copy if the download failed, so there is still a copy to
	# work with.

	if [ ${status} -ne 0 ]; then
		echo "Failed to load backup (exit code ${status}), keeping the old copy" | writelog
		rm -rf "${learn_scratch_dir}"

		if [ -d "${old_scratch_dir}" ]; then
			mv "${old_scratch_dir}" "${learn_scratch_dir}"
		fi

		return ${status}
	fi

	rm -rf "${old_scratch_dir}"
}

storebackup() {
	rm -f "${learn_scratch_dir}.7z.gz"

	7z a ${learn_scratch_dir}.7z ${learn_scratch_dir}

	gzip -c "${learn_scratch_dir}.7z" > "${learn_scratch_dir}.7z.gz"

	aws s3 --profile ${AWS_PROFILE} cp "${learn_scratch_dir}.7z.gz" "s3://${S3_BUCKET}/translate-learn/${learn_scratch_file}" --metadata-directive REPLACE --content-encoding gzip

	local upload_status=$?

	rm "${learn_scratch_dir}.7z.gz"

	rm "${learn_scratch_dir}.7z"

	return ${upload_status}
}

retryerrors() {
	echo "Retrying errors"
	find ${learn_scratch_dir} -name '*.error'
}

learn_scratch_parent_dir="/home/me/dev/translate-learn"

if [ "${learn_domain}" == "learn.liferay.com" ]; then
	learn_group_id='23484947'
	learn_scratch_dir="${learn_scratch_parent_dir}/learn.liferay.com"
	learn_scratch_file="learn.liferay.com.7z"
else
	learn_group_id='32483059'
	learn_scratch_dir="${learn_scratch_parent_dir}/learn-uat.liferay.com"
	learn_scratch_file="learn-uat.liferay.com.7z"
fi

op() {
	if [ -f /usr/bin/op ]; then
		OP_BINARY='/usr/bin/op'
	elif [ "" != "${WINDOWS_HOME}" ]; then
		OP_BINARY="$(find "${WINDOWS_HOME}/AppData/Local/Microsoft/WinGet/Packages/" -name op.exe)"
	fi

	if [ "" != "${OP_BINARY}" ]; then
		"${OP_BINARY}" "$@"
	else
		echo 'Unable to find 1Password CLI'
	fi
}

client_id=""
client_secret=""

crowdin_username=""
crowdin_password=""
crowdin_bearer_token=""

needs_learn_credentials=false
needs_crowdin_credentials=false

if [ "sync_and_translate" == "${ACTION}" ]; then
	needs_learn_credentials=true
	needs_crowdin_credentials=true
elif [[ ${ACTION} == *learn* ]]; then
	needs_learn_credentials=true
elif [ "${SCRIPT}" == "crowdin_check.py" ] || [[ ${ACTION} == *crowdin* ]] || [[ ${ACTION} == machine_translate_* ]]; then
	needs_crowdin_credentials=true
fi

if [ "true" == "${needs_learn_credentials}" ] || [ "true" == "${needs_crowdin_credentials}" ]; then
	op signin
	op whoami
fi

if [ "true" == "${needs_learn_credentials}" ]; then
	if [ "${learn_domain}" == "learn.liferay.com" ]; then
		client_id="$(op item get "Liferay Learn Japan OAuth2 PRD" --fields "Client ID")"
		client_secret="$(op item get "Liferay Learn Japan OAuth2 PRD" --fields "Client Secret")"
	else
		client_id="$(op item get "OAuth2 learn-uat.liferay.com" --fields username)"
		client_secret="$(op item get "OAuth2 learn-uat.liferay.com" --fields credential --reveal)"
	fi
fi

if [ "true" == "${needs_crowdin_credentials}" ]; then
	crowdin_bearer_token="$(op item get "Crowdin Account Key v2" --fields "credential" --reveal)"
fi

# Must match NOTHING_TO_TRANSLATE_EXIT_CODE in translate_learn.py
NOTHING_TO_TRANSLATE_EXIT_CODE=3

# One log file per hour. sync_and_translate deletes it after uploading it.
log_file="translate_learn-$(date +%Y%m%d-%H).log"

writelog() {
	tee -a "${log_file}"
}

runaction() {
	local action="${1}"
	local script="$(scriptforaction "${action}")"

	echo '----------------------------------------------------------------' | writelog
	date | writelog
	echo "Running action ${action} using script ${script}" | writelog

	learn_domain="${learn_domain}" \
	learn_group_id="${learn_group_id}" \
	learn_scratch_dir="${learn_scratch_dir}" \
	client_id="${client_id}" \
	client_secret="${client_secret}" \
	crowdin_username="${crowdin_username}" \
	crowdin_password="${crowdin_password}" \
	crowdin_bearer_token="${crowdin_bearer_token}" \
	S3_BUCKET="${S3_BUCKET}" \
	AWS_PROFILE="${AWS_PROFILE}" \
		python -u "${script}" "${action}" 2>&1 | writelog

	return ${PIPESTATUS[0]}
}

uploadlog() {
	aws s3 --profile ${AWS_PROFILE} cp "${log_file}" "s3://${S3_BUCKET}/translate-learn/logs/${log_file}" && \
		rm "${log_file}"
}

# Applies any fixes uploaded with upload_fixes, syncs the latest articles from
# learn.liferay.com, uploads any outdated ones to Crowdin, machine translates
# them, and publishes the translations back to learn.liferay.com, stopping at
# the first step that fails. Each run handles one batch, so schedule it to run
# again later to pick up the next batch.

translateonebatch() {
	local status

	runaction apply_fixes || return $?

	# Check if we need to translate anything

	runaction copy_learn_to_local || return $?
	runaction check_outdated_articles
	status=$?

	if [ ${status} -eq ${NOTHING_TO_TRANSLATE_EXIT_CODE} ]; then
		echo 'No outdated articles, nothing to translate' | writelog

		# Still publish any applied fixes

		runaction copy_local_to_learn
		return $?
	elif [ ${status} -ne 0 ]; then
		return ${status}
	fi

	# Upload, hide code blocks, machine translate

	runaction copy_local_to_crowdin || return $?
	runaction hide_code_blocks || return $?
	runaction machine_translate_all || return $?

	# Sync translations back to learn.liferay.com

	runaction copy_crowdin_to_local || return $?
	runaction copy_local_to_learn
}

# Runs translateonebatch, then uploads the backup and the log to S3,
# even if a step failed, so that the log is available to see what went wrong.

syncandtranslate() {
	local status
	local backup_status

	translateonebatch
	status=$?

	echo '----------------------------------------------------------------' | writelog
	date | writelog
	echo "Storing backup" | writelog

	storebackup 2>&1 | writelog
	backup_status=${PIPESTATUS[0]}

	if [ ${backup_status} -ne 0 ]; then
		echo "Failed to store backup (exit code ${backup_status})" | writelog
	fi

	echo "Finished with exit code ${status}" | writelog

	uploadlog || echo "Failed to upload log, left at ${log_file}"

	if [ ${status} -ne 0 ]; then
		return ${status}
	fi

	return ${backup_status}
}

if [ "load_backup" == "${ACTION}" ]; then
	loadbackup
	exit $?
elif [ "refresh_backup" == "${ACTION}" ]; then
	refreshbackup
	exit $?
elif [ "store_backup" == "${ACTION}" ]; then
	storebackup
	exit $?
elif [ "${ACTION}" == "retry_errors" ]; then
	retryerrors
	exit $?
elif [ "sync_and_translate" == "${ACTION}" ]; then
	syncandtranslate
	exit $?
elif [ "" == "${ACTION}" ]; then
	echo 'Unable to identify action'
	exit 1
fi

runaction "${ACTION}"