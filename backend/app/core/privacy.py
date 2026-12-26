"""Conservative browser-aligned masking, including malformed synthetic IDs."""

import json
import re
import unicodedata
from dataclasses import dataclass
from hashlib import sha256

PRIVACY_POLICY_VERSION = "v4-entities-3"
# The browser consumes the same digit table and patterns through the read-only
# metadata endpoint. Each normalized code point keeps its original position.
DIGIT_ZEROS = [point for point in range(0x110000)
               if unicodedata.category(chr(point)) == "Nd" and unicodedata.decimal(chr(point)) == 0]

IGNORED_POINTS = [0xAD, 0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF]
SPACE_POINTS = [0x0B, 0x0C, 0x85, 0xA0, 0x1680, *range(0x2000, 0x200B), 0x2028, 0x2029, 0x202F, 0x205F, 0x3000]
_CHAR_MAP = {**{point: " " for point in SPACE_POINTS}, 0xFF38: "X", 0xFF58: "x"}
_H = r"[ \t\u00a0\u202f\u3000]"
SEPARATOR_PATTERN = rf"(?:{_H}{{1,4}}|{_H}{{0,4}}-{_H}{{0,4}}|{_H}{{0,4}}(?:\r\n|\r|\n){_H}{{0,4}})"
_ID = re.compile(rf"(?<!\d)(?:\d{{6}}(?:{SEPARATOR_PATTERN})?\d{{8}}(?:{SEPARATOR_PATTERN})?\d{{3}}[\dXx]|\d{{15}})(?![\dXx])", re.ASCII)
_PHONE = re.compile(rf"(?<!\d)(?:\+?86(?:{SEPARATOR_PATTERN})?)?1\d{{2}}(?:{SEPARATOR_PATTERN})?\d{{4}}(?:{SEPARATOR_PATTERN})?\d{{4}}(?!\d)", re.ASCII)
_LEFT_DIGIT = re.compile(rf"[0-9](?:{SEPARATOR_PATTERN})?$", re.ASCII)
_RIGHT_DIGIT = re.compile(rf"^(?:{SEPARATOR_PATTERN})?[0-9]", re.ASCII)


def _bounded_candidate(text, match):
    return not (_LEFT_DIGIT.search(text[max(0, match.start() - 12):match.start()]) or
                _RIGHT_DIGIT.search(text[match.end():match.end() + 12]))


# Shared Python/ECMAScript subset. Each field has a bounded value and an
# explicit terminator; no free-form scan to end of paragraph.
_HAN = r"[\u3400-\u9fff]"
_FIELD = r"(?:身份证(?:号码|号)?|证件(?:号码|号)?|联系(?:电话|方式|地址)|电话|手机(?:号码|号)?|住址|地址|签字|甲方|乙方|租金|押金|建筑面积|日期)"
_PARTY = r"(?:出租人|承租人|出租方|承租方|甲方|乙方)"
_LABEL = rf"(?:{_PARTY}(?:[（(]{_PARTY}[）)])?(?:姓名|[（(]签字[）)])?|姓名|联系人|收款人|签字)"
_END = rf"(?=$|{_FIELD}|签约|[和及与](?=[ \t]*(?:{_HAN}{{2}}|\[))|[^\u3400-\u9fffA-Za-z·])"
# Deliberately conservative. Unknown 市 names are part of the detail.
_CITIES = ("北京 天津 上海 重庆 杭州 广州 深圳 苏州 南京 成都 武汉 西安 郑州 宁波 青岛 厦门 福州 "
           "合肥 长沙 哈尔滨 沈阳 长春 石家庄 济南 太原 南昌 南宁 贵阳 昆明 海口 兰州 西宁 银川 "
           "呼和浩特 乌鲁木齐 拉萨 大连 无锡 常州 东莞 佛山 温州 珠海 徐州 嘉兴 金华 绍兴 惠州 "
           "泉州 南通 中山 烟台 唐山 洛阳 绵阳 芜湖 桂林 台州 宁德 保定 廊坊").split()
_CITY = "(?:" + "|".join(_CITIES) + ")市"
_AREA = (r"(?:香港特别行政区|澳门特别行政区|[\u3400-\u9fff]{2,8}?(?:省|自治区))?"
         rf"(?:(?:\r\n|\r|\n)?{_CITY})?")
_ADDRESS = r"(?:房屋(?:所在地|地址|坐落(?:于|在)?|位于)|坐落于|位于|通讯地址|联系地址|详细地址|地址|住址|住所地?)"
_BREAK = r"[ \t]*(?:\r\n|\r|\n)[ \t]*"
_PERSON = rf"(?:{_HAN}{{1,16}}(?:·{_HAN}{{1,16}}){{1,3}}|{_HAN}{{2,4}}?)"
_STOP = (r"(?:的?房屋|出租给|租给|交房|入住|产权|违约|附件|期限|交付|房屋建筑面积|建筑面积|使用面积|套内面积|面积|月租|年租|租金|押金|租期|租赁期|日期|起租|"
         rf"电话|手机|证件|身份证|联系|房租|总价|建筑|房屋面积|楼面面积|户型|用途|每月|计租|付款|滞纳金|违约金|{_FIELD}|"
         r"(?:自|于)?[0-9０-９]{4}[-年/.]|[0-9０-９]+(?:[.．][0-9０-９]+)?(?:平方米|㎡|元|%|％|天|个月))")
# Match one bounded line at a time. Never consume a new field or a
# quantity (including the leading digit of an unlabelled area or price).
_UNIT = rf"(?:(?!{_STOP})[\u3400-\u9fffA-Za-z0-9０-９\-#号 \t])"
ENTITY_RULES = {
    "name": rf"({_LABEL})(?:[ \t]*[:：][ \t]*|[ \t]+)",
    "person": rf"(?:\[(?:甲方姓名|乙方姓名|姓名[0-9]+)\]|{_PERSON}){_END}",
    "join": r"(?:[ \t]*[、，,；;/／][ \t]*[和及与]?[ \t]*|[ \t]*[和及与][ \t]*|[ \t]+)",
    "line": _BREAK,
    "continuation": _BREAK + rf"(?=(?!{_STOP})(?:[A-Za-z0-9]{{1,8}}(?:号|栋|幢|楼|单元|室|层)|{_HAN}{{1,24}}(?:路|街|巷|区|县|镇|村|小区|号|栋|室)))",
    "id_run": r"(?:身份证|证件)(?:号码|号)?[ \t]*[:：]?[ \t]*([0-9Xx]{19,})",
    "adjacent": rf"(?<![0-9])[0-9]{{6}}(?:{SEPARATOR_PATTERN})?[0-9]{{8}}(?:{SEPARATOR_PATTERN})?[0-9]{{3}}[Xx]$",
    "residual": (r"\[详细地址\][ \t\r\n]*(?:[\u3400-\u9fff]{1,32}(?:路|街|巷|小区)|[A-Za-z0-9]+[ \t]*(?:室|号|楼|栋|幢|层|单[ \t]*元))"
                 r"|\[(?:甲方姓名|乙方姓名|姓名[0-9]+)\]·"),
    "non_name": (r"^(?:恒大|碧桂园|链家|自如|贝壳|我爱我家|龙湖|保利)$|"
                 r"^(?:双方|证件|编号|手机|住址|受托人|经办人|附件|期限|委托|特别约定|按期|协商|配合|履行|办理|安排|缴纳|验收|提供|核实|确认|租赁|交房|入住|产权|违约|联系人|收款人|通讯地址|维修|返还|另行通知|某某|万科|管理|清洁|修缮|支付|押金|租金|面积|日期|滞纳金|违约金|出租方|承租方|签约|交付|按月|每月|每年|租期|"
                 r"请|可在|建议|可以|要求|核对|需核对|需确认|有权|请核对|请确认|应当|应付|应支付|应于|房东|租客|租户|不得|负责|须|同意|支付|承担|签署|签字|签名|盖章|姓名|电话|地址|身份证|房屋|示例|个人信息|真实姓名|双方姓名|联系方式|具体地址|出租人|承租人|甲方|乙方|未填|无此|不详|待定|空白|租赁|退还|按约|提前)|(?:地产|集团|中介|公寓|置业|房产|物业|居委会|公司|企业|中心|机构|银行|单位|所有人)$"),
    "before": r"(?:^|[ \t\r\n，。；、,;|（(：:]|收到|通知|支付给|交给|退给|转给|向|由|与|给|及|和|请|为|对)$",
    "after": r"^(?:$|[ \t\r\n，。；、,;|）)]|应|须|支付|收到|收取|退还|承担|签署|负责|同意|有权|不得|将|已|确认|签收|通知|交付|交纳|缴纳|出具|向|与|给|履行|提出)",
    "address": _ADDRESS + rf"[ \t]*[:：]?[ \t]*(?:{_BREAK})?",
    "region": "^" + _AREA,
    "detail": _UNIT + "{1,512}",
    "structure": r"(?:[\u3400-\u9fff]{1,12}(?:市|区|县|街道|乡|镇|村|路|巷|弄|小区|花园|公寓)|[0-9０-９]+(?:号|栋|楼|幢|室|单元))",
    "generic": r"^(?:人民法院|法院|房屋所在地|所在地|有关|约定|该|本市|本区|小区内|同一|附近|示例|不详|未填|待定)",
}
REPLACEMENTS = {"phone": "***", "id": "***", "address": "[详细地址]",
                "甲方": "[甲方姓名]", "乙方": "[乙方姓名]", "name": "[姓名N]"}
_RULE = {key: re.compile(pattern) for key, pattern in ENTITY_RULES.items()}


def _addresses(text, *, guard=False):
    for match in _RULE["address"].finditer(text):
        pos = match.end()
        region = _RULE["region"].match(text[pos:pos+40])[0]
        start = pos + len(region)
        gap = _RULE["line"].match(text, start)
        if gap and region:
            start = gap.end()
        end = start
        for line in range(5):
            part = _RULE["detail"].match(text, end)
            if not part:
                break
            end = part.end()
            more = _RULE["continuation"].match(text, end)
            if not more:
                break
            if line < 4:
                end = more.end()
        value = text[start:end].rstrip(" \t")
        # Never accept a prefix when a bound cut off a longer address.
        if _RULE["detail"].match(text, end) or _RULE["continuation"].match(text, end):
            if guard:
                yield start, end
            continue
        if not value or _RULE["generic"].search(value) or not _RULE["structure"].search(re.sub(r"[ \t]", "", value)):
            continue
        yield start, start + len(value)


def _names(text):
    for match in _RULE["name"].finditer(text):
        label, pos = match[1], match.end()
        while person := _RULE["person"].match(text, pos):
            name = person[0]
            if _RULE["non_name"].search(name) or _RULE["name"].match(text, pos):
                break
            if not name.startswith("["):
                yield pos, person.end(), label, name
            sep = _RULE["join"].match(text, person.end())
            if not sep:
                break
            pos = sep.end()


def _entities(text, spans):
    occupied = bytearray(len(text))

    def claim(start, end):
        if any(occupied[start:end]):
            return False
        occupied[start:end] = b"\1" * (end - start)
        return True

    for item in spans:
        claim(item["start"], item["end"])
    # A number directly after the address is a boundary even without a label.
    # Keep original code point offsets, never let a lower-priority candidate
    # swallow the number and get discarded in its entirety.
    if spans:
        text = "".join("*" if occupied[i] else ch for i, ch in enumerate(text))
    for start, end in _addresses(text):
        if claim(start, end):
            spans.append(dict(start=start, end=end, kind="address", replacement=REPLACEMENTS["address"]))

    # Local bindings expire when this scan returns. Never derive roles from
    # lessor/tenant order, or merge distinct parties sharing a role.
    roles, occurrences = {}, []
    for start, end, label, name in _names(text):
        if claim(start, end):
            roles.setdefault(name, set()).update(role for role in ("甲方", "乙方") if role in label)
            occurrences.append((start, end, name))
    if not roles:
        return
    sizes = sorted({len(name) for name in roles}, reverse=True)
    for start in range(len(text)):
        if occupied[start] or not _RULE["before"].search(text[max(0, start-3):start]):
            continue
        for size in sizes:
            end = start + size
            name = text[start:end]
            if end <= len(text) and name in roles and _RULE["after"].search(text[end:end+3]) and claim(start, end):
                occurrences.append((start, end, name))
                break
    used = set(re.findall(r"\[姓名([0-9]+)\]", text))
    freq = {role: sum(role in group for group in roles.values()) + int(REPLACEMENTS[role] in text)
            for role in ("甲方", "乙方")}
    aliases, index = {}, 1
    for start, end, name in sorted(occurrences):
        if name not in aliases:
            group = roles[name]
            role = next(iter(group)) if len(group) == 1 else None
            if role and freq[role] == 1:
                aliases[name] = REPLACEMENTS[role]
            else:
                while str(index) in used:
                    index += 1
                aliases[name] = REPLACEMENTS["name"].replace("N", str(index))
                index += 1
        spans.append(dict(start=start, end=end, kind="name", replacement=aliases[name]))


def privacy_policy() -> dict:
    return {"version": PRIVACY_POLICY_VERSION, "digit_zeros": DIGIT_ZEROS,
            "id_pattern": _ID.pattern, "phone_pattern": _PHONE.pattern,
            "ignored_points": IGNORED_POINTS, "space_points": SPACE_POINTS,
            "engine": "fold-entities-v4", "entity_rules": ENTITY_RULES, "replacements": REPLACEMENTS, "replacement": "***",
            "char_map": {str(point): char for point, char in _CHAR_MAP.items()},
            "separator_pattern": SEPARATOR_PATTERN}


@dataclass(frozen=True)
class SafeText:
    text: str
    policy_version: str
    fingerprint: str


def safe_payload(text: str) -> SafeText:
    safe = redact_pii(text)
    return SafeText(safe, PRIVACY_POLICY_VERSION, sha256(safe.encode("utf-8")).hexdigest())


def _fold(text):
    view, indices = [], []
    for index, char in enumerate(text):
        point = ord(char)
        if point not in IGNORED_POINTS:
            view.append(str(unicodedata.decimal(char)) if char.isdecimal() else _CHAR_MAP.get(point, char))
            indices.append(index)
    return "".join(view), indices


def _split_ids(run):
    """Choose a complete cover, preferring the longer ID at ambiguous boundaries."""
    size = len(run)
    widths = bytearray(size+1)
    if _PHONE.fullmatch(run[-11:]):
        widths[size-11] = 11
    for pos in range(size-15, -1, -1):
        for width in (18, 15):
            end = pos + width
            if end > size or (end < size and not widths[end]):
                continue
            # The final character of an 18-digit ID may also be X/x.
            digits_end = end-1 if width == 18 else end
            if run[pos:digits_end].isascii() and run[pos:digits_end].isdigit():
                widths[pos] = width
                break
    return widths


def _numbers(text):
    spans = []
    occupied = bytearray(len(text))

    def add(start, end, kind):
        if not any(occupied[start:end]):
            occupied[start:end] = b"\1" * (end - start)
            spans.append(dict(start=start, end=end, kind=kind, replacement=REPLACEMENTS[kind]))

    # Numeric-only runs are ambiguous unless an explicit ID label governs them.
    for match in _RULE["id_run"].finditer(text):
        widths = _split_ids(match[1])
        base = match.start(1)
        if not widths[0]:
            # Leave the complete field available for correction. Never mask
            # just its tail and lose the evidence needed by the outbound guard.
            occupied[base:match.end()] = b"\1" * len(match[1])
            continue
        offset = 0
        while offset < len(match[1]):
            width = widths[offset]
            add(base+offset, base+offset+width, "phone" if width == 11 else "id")
            offset += width
    for kind, pattern in (("id", _ID), ("phone", _PHONE)):
        for match in pattern.finditer(text):
            if _bounded_candidate(text, match):
                add(match.start(), match.end(), kind)
    # Work back from a complete candidate. An X terminator separates the
    # preceding ID from its neighbour without splitting ordinary digit runs.
    for item in tuple(spans):
        end = item["start"]
        while end and not occupied[end-1] and text[end-1] in "Xx":
            prefix = text[max(0, end-64):end]
            previous = _RULE["adjacent"].search(prefix)
            if not previous or not _bounded_candidate(prefix, previous):
                break
            add(end-len(previous[0]), end, "id")
            end -= len(previous[0])
    return spans


_MASKED_PERSON = re.compile(r"\[(?:甲方姓名|乙方姓名|姓名[0-9]+)\]")


def _residual_name(text):
    for marker in _MASKED_PERSON.finditer(text):
        join = _RULE["join"].match(text, marker.end())
        if not join or _RULE["name"].match(text, join.end()):
            continue
        person = _RULE["person"].match(text, join.end())
        if person and not person[0].startswith("[") and not _RULE["non_name"].search(person[0]):
            return True
    return False


def _unsafe_value(text):
    return bool(_RULE["id_run"].search(text) or _numbers(text)
                or next(_addresses(text, guard=True), None)
                or _RULE["residual"].search(text) or _residual_name(text))


def _leak(text):
    if _unsafe_value(text):
        return True
    return next(_names(text), None) is not None


# Generated role headings may contain instructions rather than signatories.
# Parse the entire value up to a field separator before checking a name.
_OUTPUT_ACTION = re.compile(
    r"^(?:需|须|应当|应于|可以|已|先|再|办理|安排|承担|处理|检查|核实|确认|说明|负责|提供|维修|返还|退还|协商|通知)"
    r"|(?:房屋|费用|合同|租金|押金|手续|凭证|义务|责任|权利|协议|材料|证明)$")
_OUTPUT_VALUE = re.compile(r"[^，。；,;|\r\n]{1,80}")


# A bare role introduces both people and free-form commentary. Require
# positive name evidence there. Explicit name fields retain rare surnames.
_SURNAME = re.compile(
    r"^(?:欧阳|司马|上官|诸葛|夏侯|皇甫|慕容|令狐|司徒|南宫|公孙|尉迟|东方|长孙|"
    r"[赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳"
    r"鲍史唐费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄穆萧尹姚邵汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪"
    r"舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林钟徐邱骆高夏蔡田樊胡凌霍万柯卢莫丁邓洪包左石崔龚程刘曾肖段廖赖谭白龙"
    r"郁叶邢蒙乔翟冉侯贺邝易向武温闫申辛覃池耿文关阎尉詹代晏解宁尚隋巫])")


def _output_name(text):
    for match in _RULE["name"].finditer(text):
        pos = match.end()
        while person := _RULE["person"].match(text, pos):
            value = _OUTPUT_VALUE.match(text, pos)
            if not person[0].startswith("["):
                if _RULE["non_name"].search(person[0]) or _RULE["name"].match(text, pos):
                    break
                if match[1] in _ROLE_HEADINGS:
                    if value and _OUTPUT_ACTION.search(value[0].strip()):
                        break
                    if "·" not in person[0] and not _SURNAME.match(person[0]):
                        break
                return True
            sep = _RULE["join"].match(text, person.end())
            if not sep:
                break
            pos = sep.end()
    return False


_ROLE_HEADINGS = {"甲方", "乙方", "出租人", "承租人", "出租方", "承租方"}
_PRIVATE_KEY = re.compile(rf"(?:{_LABEL}|{_ADDRESS}|身份证(?:号|号码)?|证件(?:号|号码)?)")


def unsafe_egress(payload, *, trusted_ids=False) -> bool:
    """Walk the decoded envelope, preserving labels through lists and JSON strings."""
    pending = [(payload, "", 0, trusted_ids)]
    while pending:
        value, label, depth, trusted = pending.pop()
        if depth > 32:
            return True
        if isinstance(value, dict):
            for key, item in value.items():
                if trusted and key in {"question_id", "clause_id", "law_id", "evidence_ids"}:
                    continue
                key = _fold(key)[0].strip().rstrip(":：")
                if _leak(key):
                    return True
                pending.append((item, key if _PRIVATE_KEY.fullmatch(key) else label, depth+1, trusted))
        elif isinstance(value, list):
            pending.extend((item, label, depth+1, trusted) for item in value)
        elif isinstance(value, (str, int, float)):
            raw = str(value).strip()
            if raw.startswith(("{", "[", '"')):
                try:
                    decoded = json.loads(raw)
                except json.JSONDecodeError:
                    pass
                except (RecursionError, ValueError):
                    return True
                else:
                    pending.append((decoded, label, depth+1, False))
                    continue
            text = _fold(raw)[0]
            if _leak(text) or (label and _leak(f"{label}：{text}")):
                return True
    return False


def unsafe_output(text: str) -> bool:
    """Validate concrete values without applying input-side alias propagation."""
    view, _ = _fold(text)
    return _unsafe_value(view) or _output_name(view)


def redact_report(text: str) -> dict:
    view, indices = _fold(text)
    spans = _numbers(view)
    _entities(view, spans)
    for item in spans:
        item["start"] = indices[item["start"]]
        item["end"] = indices[item["end"]-1] + 1
    spans.sort(key=lambda item: item["start"])
    pieces, offset = [], 0
    for item in spans:
        pieces.extend([text[offset:item["start"]], item["replacement"]])
        offset = item["end"]
    pieces.append(text[offset:])
    return {"safe_text": "".join(pieces), "spans": spans,
            "counts": {kind: sum(item["kind"] == kind for item in spans) for kind in ("phone", "id", "name", "address")}}


def redact_pii(text: str) -> str:
    return redact_report(text)["safe_text"]
