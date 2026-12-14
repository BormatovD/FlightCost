"""Run one published tariff edition and hand off its individual drafts."""

from datetime import date, timedelta
from hashlib import sha256
import json

from . import notify
from .tariff_network_drafts import network_drafts
from .tariff_networks import network_urls, tariff_networks
from .tariff_provenance import Provenance, SourcePlan, _read_json, _write_json
from .tariff_sources import SourceCache, canonical_url


# A change to the compact model output requires re-reading cached publications.
NETWORK_FORMAT = 1
NETWORK_TASK = """# Тарифная публикация сети

Издатель указан в in/network.json. Изучи подготовленные официальные документы
из in/charge-sources.json. Официальные страницы подтверждения и перечни ИКАО
дают даты и применимость. Ставки выписывай из tariff_urls в in/network.json.
Для PDF используй локально извлечённый текст in/charge-source-*.txt.

Разбери таблицу один раз для ИКАО из airports в in/network.json. Код из списка — кандидат.
Список в charge-sources.json служит проверке общей области действия.
Сверь аэропорт, дату, группу, применимость каждой статьи к регулярным
пассажирским рейсам, исключения и версию. Объединяй в группу аэропорты только
при совпадении всех выписанных правил. Аэропорт со своими условиями получает
свою группу. Не указывай ИКАО вне списка и не повторяй ИКАО в разных группах.
При отсутствии подтверждения ожидаемо оставить ИКАО без готового тарифа.
Выбирай действующие и опубликованные будущие ставки. Не переноси общую
ставку на исключение. Сохрани условия и непересекающиеся периоды редакций.

Запиши единственный файл out/network-tariffs.json:
{
  "groups": [{
    "airports": ["ИКАО"],
    "scope": {"url": "официальный источник", "where": "раздел", "quote": "применимость"},
    "tariff": {"source": "издание", "source_url": "URL", "valid_from": "ГГГГ-ММ-ДД",
               "partial": true, "rules": [...], "evidence": [...], "doubts": [...]}
  }],
  "doubts": ["почему отсутствуют ставки и какие ИКАО затронуты"]
}

В tariff применяй schema.md и шаги 2–4 SKILL.md. Файл программы будет
собран по одной схеме для каждого ИКАО. Для каждой статьи обязательны
свой source_url, source_note и сопоставимая дословная цитата со страницы
ставки в массиве evidence с code, when ({} без условий), quote и where.
Цитата до 300 знаков должна включать опубликованную сумму или шкалу.
Если у ставки повторяются код, условия и сумма в разных редакциях, укажи
её valid_from в evidence для каждой редакции. Для каждой статьи нужна подтверждённая дата valid_from и source evidence.
Для уже проверенной общей даты из verified_dates используй date_ref.
Новую общую дату можно записать в out/network-dates.json:
{"records": {"ключ": {"code": "*", "airports": ["ИКАО"], "date": "ГГГГ-ММ-ДД",
 "url": "официальный источник", "where": "раздел", "quote": "пункт о вступлении"}}}
Если срок или применимость статьи установлены отдельно, укажи её date_evidence.
Дата публикации не заменяет дату действия. При отсутствии читаемых ставок
сохрани {"groups": [], "doubts": ["причина"]}. Индивидуальные JSON не пиши.
"""


def _url(value):
    try:
        return canonical_url(value)
    except ValueError:
        return None


def _valid_result(record):
    return (isinstance(record, dict) and isinstance(record.get("groups"), list)
            and isinstance(record.get("doubts", []), list))


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=True, sort_keys=True).encode()).hexdigest()


def _source_fingerprint(provenance, plan, index_url):
    identities = []
    for url in plan.sources:
        doc = provenance.documents.get(url)
        if doc is None:
            continue
        content = _digest(" ".join(doc.text.split())) if url == index_url else doc.sha256
        identities.append((url, content))
    return _digest([NETWORK_FORMAT, plan.airports, sorted(identities)])


def _checked(path, day, targets, network):
    row = _read_json(path)
    return (isinstance(row, dict) and row.get("day") == day
            and row.get("config") == _digest(vars(network))
            and targets <= set(row.get("airports") or ()))


def _record_check(path, day, targets, network, fingerprint, reason):
    previous = _read_json(path)
    config = _digest(vars(network))
    if (isinstance(previous, dict) and previous.get("day") == day
            and previous.get("config") == config and previous.get("fingerprint") == fingerprint):
        targets = targets | set(previous.get("airports") or ())
    _write_json(path, {"day": day, "config": config, "airports": sorted(targets),
                       "fingerprint": fingerprint, "reason": reason})


def _read_rates(runner, workspace, path, model):
    try:
        response = runner.exec("charges", workspace, NETWORK_TASK, model)
    except (OSError, RuntimeError) as error:
        runner.charges_reason = runner.stop_reason or "failed_start"
        runner.say(f"Сбор тарифа сети не запущен. {error}", "warn")
        return None
    runner.charges_reason = runner._charges_execution_reason(response)
    if response.get("status") != "ok":
        return None
    payload = _read_json(path)
    if not _valid_result(payload):
        runner.charges_reason = runner.charges_reason or "no_valid_drafts"
        runner.say("Агент не вернул структурированный тариф сети. Источник можно проверить повторно.", "warn")
        return None
    return payload, response.get("costUsd")


def _day(value):
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def checked_tariff_day(document):
    value = document.get("checked_at") if isinstance(document, dict) else None
    if not isinstance(value, str):
        return None
    return _day(value.split("T", 1)[0])


def recently_loaded(directory, codes, since, today):
    wanted = set(codes)
    if not wanted:
        return set()
    found = set()
    for path in directory.glob("*-*.json"):
        icao = path.name.split("-", 1)[0]
        if icao not in wanted or icao in found:
            continue
        source = _read_json(path)
        for doc in source if isinstance(source, list) else (source,):
            checked = checked_tariff_day(doc)
            if checked is not None and since <= checked <= today:
                found.add(icao)
                break
        if found == wanted:
            break
    return found


def _scoped_groups(groups, included):
    result = []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("airports"), list):
            continue
        members = [code for code in group["airports"] if isinstance(code, str) and code in included]
        if members:
            result.append({**group, "airports": members})
    return result


def _article_key(rule):
    return rule["code"], _digest([rule.get("when") or {}, str(rule.get("variant") or "")])


def _previous_dates(directory, icao):
    """Use the accepted files accessible to the agent, including future rules."""
    latest = {}
    for path in directory.glob(f"{icao}-*.json"):
        source = _read_json(path)
        for doc in source if isinstance(source, list) else (source,):
            if not isinstance(doc, dict):
                continue
            for rule in doc.get("rules") or ():
                if not isinstance(rule, dict) or not isinstance(rule.get("code"), str):
                    continue
                day = _day(rule.get("valid_from", doc.get("valid_from")))
                if day is not None:
                    key = _article_key(rule)
                    latest[key] = max(day, latest.get(key, date.min))
    return latest


def _new_edition(draft, latest):
    if not latest:
        return None
    retained = []
    for rule in draft["rules"]:
        day = _day(rule.get("valid_from", draft.get("valid_from")))
        if day is not None and day > latest.get(_article_key(rule), date.min):
            retained.append({**rule, "valid_from": day.isoformat()})
    if not retained:
        return None
    draft = {**draft, "rules": retained, "partial": True,
             "valid_from": min(rule["valid_from"] for rule in retained)}
    draft.pop("unpriced", None)
    return draft


def _export(runner, network, workspace, state, targets, payload, provenance, rate_urls,
            fingerprint, today, cost, have, charge_directory):
    from .agent_run import validate_charges_draft

    drafts, errors = network_drafts(payload, targets, provenance, rate_urls)
    exported = []
    without_new_rule = []
    for icao, draft in sorted(drafts.items()):
        if icao in have:
            draft = _new_edition(draft, _previous_dates(charge_directory, icao))
            if draft is None:
                without_new_rule.append(icao)
                continue
        name = f"charges-{icao}-{today.year}-{fingerprint[:16]}.json"
        path = workspace / "out" / name
        _write_json(path, {**draft, "checked_at": today.isoformat()})
        try:
            count = validate_charges_draft(path, icao, provenance=provenance)
            if not count:
                raise ValueError("парсер не вернул тарифных записей")
        except (OSError, ValueError, TypeError) as error:
            errors[icao] = str(error)
            continue
        # Same revision and ICAO have the same immutable name across retries.
        destination = runner.out / name
        runner.out.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            path.chmod(0o640)
            path.replace(destination)
        exported.append(name)

    unresolved = sorted(targets - drafts.keys() - errors.keys())
    verdict = {"exported": exported, "errors": errors, "without_new_rule": without_new_rule,
               "unresolved": unresolved, "doubts": payload.get("doubts", [])}
    _write_json(workspace / "validation.json", verdict)
    if exported:
        for name in exported:
            state[name[8:12]] = {"status": "draft", "at": today.isoformat(),
                                 "network": network.id, "edition": fingerprint, "file": name[8:]}
        # Put the relay request in the spool first. A retry after interruption
        # sees stable filenames and therefore never creates a second draft copy.
        for offset in range(0, len(exported), notify.MAX_DRAFTS_PER_MESSAGE):
            names = exported[offset:offset + notify.MAX_DRAFTS_PER_MESSAGE]
            cost_note = f" Стоимость разбора {cost:.2f} USD." if cost is not None and not offset else ""
            notify.post(f"Тарифы {network.publisher}. Черновиков на проверку {len(names)}."
                        f"{cost_note} Осталось без подтверждения {len(unresolved) + len(errors)}.",
                        drafts=names, spool=runner.spool)
        runner.save_charges_state(state)
    elif errors:
        runner.say(f"Тарифы {network.publisher}. Не прошли проверку {len(errors)} ИКАО. "
                   f"{next(iter(errors.values()))[:400]}", "warn")
    return len(exported), bool(errors)


def _awaiting_review(row, directory):
    if row.get("status") != "draft":
        return False
    name = row.get("file")
    return not (isinstance(name, str) and name == name.rsplit("/", 1)[-1] and (directory / name).is_file())


def collect_network_tariffs(runner, todo, registry, supplements, have, state, deferred,
                            model, today, charge_directory, priority=None):
    """Try one edition before airport-by-airport collection, if a source is ready."""
    from .agent_run import WATCH_DAYS, prepare_charge_workspace

    cache = SourceCache(runner.home / "tariff-source-cache")
    history = runner.home / "tariff-network-results"
    excluded_airports = set(todo.get("not_found_outside_regular_passenger") or ())
    waiting = {code for code, row in state.items() if _awaiting_review(row, charge_directory)}
    networks = tariff_networks(todo, registry, supplements, today=today)
    members = {code for network in networks for code in network.airports}
    since = today - timedelta(days=WATCH_DAYS)
    loaded = recently_loaded(charge_directory, members & have, since, today)
    recently_watched = {code for code, row in runner.watch_state().items()
                        if code in have and isinstance(row, dict)
                        and state.get(code, {}).get("status") != "refresh"
                        and since <= (_day(row.get("at")) or date.min) <= today}
    blocked = set(deferred) | excluded_airports | waiting | loaded | recently_watched
    day = today.isoformat()
    covered_by_network = set()
    for network in sorted(networks, key=lambda group: not (set(group.airports) - have - blocked)):
        if priority and priority not in network.airports:
            continue
        members = tuple(code for code in network.airports if code not in excluded_airports)
        missing = set(members) - blocked - have
        # Already grouped queue items should not spend another model call per
        # airport. Rows pointing to other publishers remain in the old queue.
        owned_urls = {*network.urls, *network.superseded_urls, network.index_url}
        rows = todo.get("airports") or {}
        covered_by_network.update(code for code in missing
                                  if (url := _url(rows.get(code, {}).get("url"))) and url in owned_urls)
        refresh = {code: _url(state[code].get("url")) for code in members
                   if state.get(code, {}).get("status") == "refresh" and code not in blocked}
        targets = set(members) - blocked
        check_path = history / f"check-{network.id}.json"
        if not targets or _checked(check_path, day, targets, network):
            continue
        rate_urls = network_urls(network, cache, today=today)
        if priority and refresh.get(priority) not in rate_urls:
            continue
        # Include the directory page for source/date evidence, while keeping
        # its links separate from the URLs which can supply monetary rules.
        sources = tuple(dict.fromkeys(url for url in (*rate_urls, network.index_url, network.scope_url) if url))
        workspace = runner.workspace("charges", network.id)
        plan = SourcePlan(members, sources, sources)
        provenance = Provenance(plan, cache, runner.home / "tariff-network-dates", workspace)
        provenance.prepare()
        readable = tuple(url for url, row in zip(sources, provenance.manifest["sources"])
                         if url in rate_urls and row.get("text"))
        if not readable:
            _record_check(check_path, day, targets, network, None, "no_readable_rates")
            continue
        fingerprint = _source_fingerprint(provenance, plan, network.index_url)
        cached_path = history / f"{fingerprint}.json"
        cached = _read_json(cached_path) or {}
        payload = cached.get("tariffs")
        if not _valid_result(payload):
            cached, payload = {}, {"groups": [], "doubts": []}
        known = set(cached.get("airports") or ())
        retry = set(cached.get("retry") or ()) if cached.get("day") != day else set()
        selected = (targets - known) | (targets & retry)
        cost = None
        date_records = cached.get("dates") or {}
        date_path = workspace / "out" / "network-dates.json"
        if date_records:
            _write_json(date_path, {"records": date_records})
            provenance.learn_network()
        if selected:
            if not runner.budget_ok("charges"):
                runner.charges_reason = runner.stop_reason or "budget"
                return 0, covered_by_network
            prepare_charge_workspace(workspace)
            approved = [provenance.document(url).url for url in readable]
            _write_json(workspace / "in" / "network.json", {"publisher": network.publisher,
                        "airports": sorted(selected), "tariff_urls": approved})
            result = _read_rates(runner, workspace, workspace / "out" / "network-tariffs.json", model)
            if result is None:
                _record_check(check_path, day, targets, network, fingerprint, "parse_pending")
                return 0, covered_by_network
            returned, cost = result
            payload = {"groups": _scoped_groups(payload["groups"], known - selected)
                                  + _scoped_groups(returned["groups"], selected),
                       "doubts": returned.get("doubts", [])}
            new_dates = (_read_json(date_path) or {}).get("records")
            if isinstance(new_dates, dict):
                date_records = {**date_records, **new_dates}
                _write_json(date_path, {"records": date_records})
                provenance.learn_network()
            cached = {"tariffs": payload, "dates": date_records, "day": day,
                      "airports": sorted(known | selected),
                      "retry": sorted(set(cached.get("retry") or ()) - selected)}
            _write_json(cached_path, cached)
        number, rejected = _export(runner, network, workspace, state, targets, payload, provenance, readable,
                                   fingerprint, today, cost, have, charge_directory)
        if selected:
            if rejected or not (payload["groups"] or payload.get("doubts")):
                cached["retry"] = sorted(set(cached["retry"]) | (selected - known))
            _write_json(cached_path, cached)
        _record_check(check_path, day, targets, network, fingerprint, "drafts" if number else "no_valid_drafts")
        return number, covered_by_network
    return None, covered_by_network
