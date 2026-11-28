#!/usr/bin/env bash
# Apply the revision fetched by deploy.sh using scripts from that same revision.
set -euo pipefail
ROOT=/srv/fca
cd "$ROOT/app"
before=${1:?previous revision}
after=$(git rev-parse --short HEAD)

publish_owner_ops() {
	local tree commit expected observed_tree observed_commit release outcome
	[ -f /opt/fca-owner-ops/publish-tree ] || return 0
	read -r expected < /opt/fca-owner-ops/publish-tree
	tree=$(git rev-parse 'HEAD^{tree}')
	[ "$tree" = "$expected" ] || return 0
	commit=$(git rev-parse HEAD)
	printf '%s\n' "$commit" > "$ROOT/owner-ops.ready"
	for _ in $(seq 1 245); do
		if [ -r /opt/fca-owner-ops/publish-result ]; then
			read -r observed_tree observed_commit release outcome < /opt/fca-owner-ops/publish-result
			if [ "$observed_tree" = "$tree" ] && [ "$observed_commit" = "$commit" ]; then
				if [ "$outcome" = applied ]; then
					echo "службы владельца переключены, выпуск $release"
					return 0
				fi
				echo "не удалось переключить службы владельца" >&2
				return 1
			fi
		fi
		sleep 5
	done
	echo "нет подтверждения переключения служб владельца" >&2
	return 1
}

"$ROOT/venv/bin/pip" install --quiet --disable-pip-version-check -e ".[pdf]"
designer_revision=$("$ROOT/venv/bin/python" -c 'from flightcostapp.designer_route import DESIGNER_REVISION; print(DESIGNER_REVISION)')
bash "$ROOT/app/deploy/install-designer.sh" "$designer_revision"
"$ROOT/venv/bin/python" "$ROOT/app/deploy/forecast_edition.py"
echo "$after" > "$ROOT/VERSION"

sudo /usr/bin/systemctl restart fca
# Данные в репозитории (data/charges, каталог типов…) — в главную базу на
# сервере сразу, а не к ночному прогону. Без главной базы юнит пропустится.
sudo -n /usr/bin/systemctl start --no-block fca-master-refresh.service || true
sudo -n /usr/bin/systemctl restart fca-bot 2>/dev/null || true

# Выкладка удалась, только если витрина ответила и назвала новую версию.
for _ in $(seq 1 30); do
	sleep 1
	if out=$(curl -fsS 'http://127.0.0.1:8000/healthz?probe=dev' 2>/dev/null); then
		case "$out" in
			*"\"version\": \"$after\""*)
                "$ROOT/venv/bin/python" "$ROOT/app/deploy/forecast_edition.py" --live
				publish_owner_ops
				echo "витрина отвечает, версия $after"
				# Bing и Яндекс узнают о страницах сразу (IndexNow), а не при
				# следующем обходе. Только при новом коде; сбой выкладку не валит.
				if [ "$before" != "$after" ]; then
					"$ROOT/venv/bin/python" -m flightcostapp.seo indexnow || true
				fi
				exit 0 ;;
		esac
	fi
done

echo "витрина не ответила с версией $after за 30 секунд. Последние строки журнала:" >&2
journalctl -u fca -n 40 --no-pager >&2 || true
exit 1
