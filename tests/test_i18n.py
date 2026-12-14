"""Переводы витрины: у каждой фразы есть английский и немецкий.

Каталог (`web/i18n.json`) — ключ-русская фраза. Тест ловит две поломки,
которые иначе видны только глазами в чужом языке:

  * фраза обёрнута в t(), а перевода нет — в английской витрине по-русски;
  * русский текст добавлен в скрипт или разметку БЕЗ t() — то же самое,
    но ещё и мимо каталога.

Подписи разбора приходят из расчётного ядра и переводятся при отрисовке.
Формулы, комментарии и предупреждения ядра остаются исходным текстом.
"""

from __future__ import annotations

import ast
import json
import pathlib
import re
import unittest

import yaml

from flightcostapp import graph

WEB = pathlib.Path(__file__).resolve().parents[1] / "flightcostapp" / "web"
CYR = re.compile(r"[А-Яа-яЁё]")
T_CALL = re.compile(r'(?<![\w$.])(?:_t|noticePattern|pickIssue)\("((?:[^"\\]|\\.)*)"\)')
MAP_T_CALL = re.compile(r"""(?<![\w$.])(?:_t|local)\(\s*("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')\s*[,)]""")
PARAMETER = re.compile(r"\{\d+\}")


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def data_map_catalogue_keys(source: str) -> set[str]:
    """Ключи интерфейса и подписи графа без идентификаторов узлов и источников."""
    presentation = [*graph.LAYERS, *(label for label, _ in graph.ROLE.values()), *graph.UI.values()]
    for node in graph.N:
        presentation.extend(node[field] for field in ("label", "unit", "formula", "emits", "note"))
        presentation.extend(edge[field] for edge in node["inputs"] for field in ("take", "unit"))
        presentation.extend(row[field] for row in node["fields"] for field in ("name", "unit", "note"))
    presentation.extend(re.findall(r"\bdata-t>([^<]+)<", source))
    keys = {norm(text) for text in presentation if CYR.search(text)}
    keys.update(norm(ast.literal_eval(key)) for key in MAP_T_CALL.findall(source))
    return keys


def route_catalogue_keys() -> set[str]:
    """Подписи шагов, единицы и составные части, приходящие из API."""
    core = ast.parse((WEB.parent / "econ.py").read_text(encoding="utf-8"))
    charges = ast.parse((WEB.parent / "charges.py").read_text(encoding="utf-8"))
    route = ast.Module(body=[node for node in core.body if isinstance(node, ast.FunctionDef)
                             and node.name in {"route_economics", "airport_rotation"}], type_ignores=[])
    keys = set()
    for tree, name in ((core, "COST_RU"), (charges, "CODE_RU"), (route, "RU_MODE")):
        assignment = next(node for node in ast.walk(tree) if isinstance(node, ast.Assign)
                          and any(isinstance(target, ast.Name) and target.id == name for target in node.targets))
        keys.update(ast.literal_eval(assignment.value).values())
    for node in ast.walk(route):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "rec":
            keys.update(arg.value for arg in (node.args[0], node.args[1], node.args[5]) if isinstance(arg, ast.Constant))
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Tuple) and [t.id for t in target.elts if isinstance(t, ast.Name)] == [
                    "G1", "G2", "G3", "G4", "G5", "G6"]
                for target in node.targets):
            keys.update(ast.literal_eval(node.value))
    fuel = ast.parse((WEB.parent / "fuel.py").read_text(encoding="utf-8"))
    for node in ast.walk(fuel):
        if isinstance(node, ast.keyword) and node.arg == "phases" and isinstance(node.value, ast.Dict):
            keys.update(key.value for key in node.value.keys if isinstance(key, ast.Constant))
    registry = yaml.safe_load((WEB.parent / "registry.yaml").read_text(encoding="utf-8"))
    source = registry["sources"]["airport_charges_tier1"]
    keys.update((source["title"], source["license"]))
    return {norm(key) for key in keys if isinstance(key, str) and CYR.search(key)}


def detail_catalogue_keys() -> set[str]:
    """Подписи и пояснения из API порогов и узла выполнимости."""
    solver = ast.parse((WEB.parent / "solve.py").read_text(encoding="utf-8"))
    constants = {target.id: node.value for node in solver.body if isinstance(node, ast.Assign)
                 for target in node.targets if isinstance(target, ast.Name)}
    keys = {text for row in ast.literal_eval(constants["MARGIN_PARAMS"]) for text in row[1:]}
    keys.update(ast.literal_eval(constants["LIMIT_ABOUT"]).values())
    margins = next(node for node in solver.body if isinstance(node, ast.FunctionDef) and node.name == "margins")
    for node in ast.walk(margins):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and any(
                isinstance(target, ast.Subscript) and getattr(target.slice, "value", None) == "note"
                for target in node.targets):
            keys.add(node.value.value)
        if isinstance(node, ast.keyword) and node.arg == "note" and isinstance(node.value, ast.Constant):
            keys.add(node.value.value)

    server = ast.parse((WEB.parent / "serve.py").read_text(encoding="utf-8"))
    context = next(node for node in server.body if isinstance(node, ast.ClassDef) and node.name == "Context")
    endpoint = next(node for node in context.body if isinstance(node, ast.FunctionDef) and node.name == "solve")
    for node in ast.walk(endpoint):
        if isinstance(node, ast.Dict):
            keys.update(value.value for key, value in zip(node.keys, node.values)
                        if getattr(key, "value", None) == "why" and isinstance(value, ast.Constant))

    graph_tree = ast.parse((WEB.parent / "graph.py").read_text(encoding="utf-8"))
    graph_nodes = {node.args[0].value: node for node in ast.walk(graph_tree) if isinstance(node, ast.Call)
                   and isinstance(node.func, ast.Name) and node.func.id == "n"
                   and node.args and isinstance(node.args[0], ast.Constant)}
    feasibility = graph_nodes["v_feas"]
    fields = {kw.arg: ast.literal_eval(kw.value) for kw in feasibility.keywords if kw.arg in {"note", "inputs"}}
    keys.add(fields["note"])
    keys.update(text for _, *texts in fields["inputs"] for text in texts)
    keys.add(ast.literal_eval(graph_nodes["v_seats"].args[2]))
    sources = yaml.safe_load((WEB.parent / "registry.yaml").read_text(encoding="utf-8"))["sources"]
    keys.update(sources[source]["title"] for source in ("fleet_reference", "ourairports"))
    return {norm(key) for key in keys if isinstance(key, str) and CYR.search(key)}


class I18n(unittest.TestCase):

    # Страницы с переводом из одного каталога. Отчёт по парку (Ф5)
    # собирается на сервере: его фразы — вызовы T("…") в Python и
    # проверяются отдельно (DOC_T), но сиротами в каталоге не считаются.
    PAGES = ("serve.html", "data.html")
    ROUTE_RESULT = WEB / "route-result-text.js"
    MAP = WEB.parent / "graph.py"
    DOC = WEB.parent / "fleetreport_doc.py"
    DOC_T = re.compile(r'(?<![\w$.])T\("((?:[^"\\]|\\.)*)"\)')

    @classmethod
    def setUpClass(cls):
        cls.cat = json.loads((WEB / "i18n.json").read_text(encoding="utf-8"))
        cls.map_catalogues = {
            lang: json.loads((WEB / f"data-map-messages-{lang}.json").read_text(encoding="utf-8"))
            for lang in ("en", "de")
        }
        markup, script = [], []
        for name in cls.PAGES:
            html = (WEB / name).read_text(encoding="utf-8")
            a = html.index('<script type="module">')
            markup.append(html[:a])
            script.append(html[a:html.rindex("</script>")])
        cls.markups, cls.scripts = markup, script
        cls.route_result = cls.ROUTE_RESULT.read_text(encoding="utf-8")
        # The calculator also embeds the network picker and line card.
        picker = [(WEB / name).read_text(encoding="utf-8")
                  for name in ("network-pick.js", "network-line.js")]
        cls.common_script = "\n".join([*script, cls.route_result, *picker])
        cls.common_keys = {norm(json.loads('"' + k + '"')) for k in T_CALL.findall(cls.common_script)}
        cls.map_keys = data_map_catalogue_keys(cls.MAP.read_text(encoding="utf-8"))
        cls.doc_keys = {norm(k) for k in cls.DOC_T.findall(cls.DOC.read_text(encoding="utf-8"))}
        cls.route_keys = route_catalogue_keys()
        cls.detail_keys = detail_catalogue_keys()

    def test_report_phrases_are_translated(self):
        for lang in ("en", "de"):
            missing = sorted(k for k in self.doc_keys if k not in self.cat[lang])
            self.assertEqual(missing, [], f"отчёт по парку без перевода на {lang}: {missing[:10]}")

    def test_every_wrapped_phrase_is_translated(self):
        for lang in ("en", "de"):
            missing = sorted(self.common_keys - self.cat[lang].keys())
            self.assertEqual(missing, [], f"нет перевода на {lang}: {missing[:10]}")

    def test_data_map_presentation_is_translated(self):
        for lang, map_catalogue in self.map_catalogues.items():
            with self.subTest(lang=lang):
                catalogue = self.cat[lang] | map_catalogue
                missing = sorted(key for key in self.map_keys
                                 if not isinstance(catalogue.get(key), str) or not catalogue[key].strip())
                self.assertEqual(len(missing), 0, f"нет перевода: {missing[:12]}")
                untranslated = sorted(key for key in self.map_keys if CYR.search(catalogue[key]))
                self.assertEqual(len(untranslated), 0, f"кириллица в переводе карты: {untranslated[:12]}")
                mismatched = sorted(key for key in self.map_keys
                                    if sorted(PARAMETER.findall(key)) != sorted(PARAMETER.findall(catalogue[key])))
                self.assertEqual(len(mismatched), 0, f"отличаются параметры подстановки: {mismatched[:12]}")
                orphans = sorted(map_catalogue.keys() - self.map_keys)
                self.assertEqual(len(orphans), 0, f"не используются на карте: {orphans[:12]}")

    def test_calculator_breakdown_has_dynamic_translations(self):
        for lang in ("en", "de"):
            self.assertEqual(sorted(self.route_keys - self.cat[lang].keys()), [], f"разбор без перевода на {lang}")

    def test_calculator_details_have_dynamic_translations(self):
        for lang in ("en", "de"):
            self.assertEqual(sorted(self.detail_keys - self.cat[lang].keys()), [], f"пояснение без перевода на {lang}")

    def test_calculator_templates_keep_all_parameters(self):
        for call in T_CALL.finditer(self.common_script):
            key = norm(json.loads('"' + call[1] + '"'))
            params = PARAMETER.findall(key)
            if call[0].startswith("noticePattern("):
                self.assertEqual(params, [f"{{{i}}}" for i in range(1, len(params) + 1)], key)
            if params:
                for lang in ("en", "de"):
                    self.assertCountEqual(PARAMETER.findall(self.cat[lang][key]), params, f"{lang}: {key}")

    def test_static_markup_is_translated(self):
        texts = set()
        for markup in self.markups:
            body = re.sub(r"<!--[\s\S]*?-->", "", markup[markup.index("<body"):])
            texts |= {norm(m) for m in re.findall(r">([^<]+)<", body) if CYR.search(m)}
            texts |= {norm(m) for m in re.findall(r'(?:placeholder|title|aria-label)="([^"]*)"', body)
                      if CYR.search(m)}
        for lang in ("en", "de"):
            missing = sorted(k for k in texts if k not in self.cat[lang])
            self.assertEqual(missing, [], f"разметка без перевода на {lang}: {missing[:10]}")

    def test_no_unwrapped_russian_in_script(self):
        s = T_CALL.sub("", self.common_script)
        s = re.sub(r"/\*[\s\S]*?\*/", "", s)
        s = re.sub(r"(^|[\s;{}(),])//[^\n]*", r"\1", s)
        # Законный русский без t(): регулярные выражения (ищут кириллицу или
        # русские предупреждения ядра — их текст приходит с сервера по-русски)
        # и служебные сообщения в консоль разработчика.
        s = re.sub(r"([\[(,=:!&|?]\s*)/(?:\\.|\[[^\]\n]*\]|[^/\n\\])+/[gimsuy]*", r"\1", s)
        s = re.sub(r"console\.\w+\([^\n]*\)", "", s)
        left = [ln.strip()[:90] for ln in s.splitlines() if CYR.search(ln)]
        self.assertEqual(left, [], "русский текст в скрипте мимо t(): " + " | ".join(left[:5]))

    def test_translation_function_is_not_shadowed(self):
        """Функция перевода называется так, как ни одна переменная витрины.

        Первая версия назвала её `t` — а `t` в витрине частое имя локальной
        переменной (тип самолёта, строка таблицы). Внутри двенадцати
        функций вызов перевода обращался к объекту и падал: «t is not a
        function», запуск витрины останавливался на третьей строке, а
        синтаксис при этом был безупречен.
        """
        binds = re.findall(r"(?:const|let|var)\s+_t\b|(?<![\w$])_t\s*=>|"
                           r"\(\s*_t\s*[,)=]|,\s*_t\s*[,)]|function\s+\w+\s*\([^)]*\b_t\b",
                           self.common_script)
        self.assertEqual(binds, [], f"имя функции перевода перекрыто: {binds}")
        for sc in self.scripts:
            self.assertEqual(len(re.findall(r"function _t\(", sc)), 1)
        self.assertNotRegex(self.route_result, r"function\s+_t\s*\(")

    def test_catalogue_has_no_orphans(self):
        keys = set(self.common_keys)
        for markup in self.markups:
            body = re.sub(r"<!--[\s\S]*?-->", "", markup[markup.index("<body"):])
            keys |= {norm(m) for m in re.findall(r">([^<]+)<", body) if CYR.search(m)}
            keys |= {norm(m) for m in re.findall(r'(?:placeholder|title|aria-label)="([^"]*)"', body)}
            t = re.search(r"<title>([^<]+)</title>", markup)
            if t:
                keys.add(norm(t.group(1)))
        keys |= self.doc_keys | self.map_keys | self.route_keys | self.detail_keys
        for lang in ("en", "de"):
            orphans = sorted(self.cat[lang].keys() - keys)
            self.assertEqual(orphans, [], f"в каталоге {lang} фразы, которых нет на странице: {orphans[:10]}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
