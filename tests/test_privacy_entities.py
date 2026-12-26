"""Offline, synthetic four-category acceptance against the actual inline browser code."""

import json
from pathlib import Path
from types import SimpleNamespace
import subprocess

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app.core.privacy import privacy_policy, redact_report, unsafe_egress, unsafe_output
from backend.app.main import app
from backend.app.schemas.proposal import ProposalRequest
from backend.app.schemas.quote_analysis import QuoteRequest
from backend.app.schemas.review import ReviewRequest
from backend.app.services.vector_store import mask_sensitive_text
from backend.app.services.model_gateway import validate_model_messages
from backend.app.services.embedding import SiliconFlowEmbeddings

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "tests/fixtures/privacy_four_categories.json").read_text(encoding="utf8"))
NORMAL = ["甲方：维修房屋。", "乙方：返还押金。", "甲方：万科。", "甲方：链家物业。",
          "联系人：另行通知。", "甲方：某某。", "甲方：东城居委会。"]
NORMAL += [f"甲方：{brand}。" for brand in ("恒大", "碧桂园", "链家", "自如", "贝壳", "我爱我家", "龙湖", "保利")]
NORMAL += ["甲方：按期维修。", "联系人：协商解决。", "乙方：配合验收。", "甲方：履行义务。",
           "甲方：负责维修。", "乙方：承担费用。"]
SEPARATORS = ("、", "和", "及", "与", "，", "；", "/", " ", ",", ";", "／")
SPACES = [chr(n) for n in range(0x2000, 0x200B)] + ["\u3000", "\v", "\f"]
LONG_ID = "0"*17 + "X"
SHORT_ID = "0"*15
PHONE = "10000000001"
RUNS = [(SHORT_ID*2, 2, 0), (LONG_ID+SHORT_ID, 2, 0), (SHORT_ID+LONG_ID, 2, 0),
        ("0"*33, 2, 0), (LONG_ID*2+PHONE, 2, 1), ("0"*36+PHONE, 2, 1),
        (SHORT_ID+PHONE, 1, 1), (SHORT_ID+LONG_ID+PHONE, 2, 1)]
BLOCKED_RUNS = ["证件："+"0"*size for size in (19, 29, 31, 32, 37, 49)]
BOUNDARIES = [
    ("甲方：张三，双方协商。", "甲方：[甲方姓名]，双方协商。"),
    ("甲方：张三，证件号：00000000000000000X", "甲方：[甲方姓名]，证件号：***"),
    ("甲方：张三，与李四。", "甲方：[姓名1]，与[姓名2]。"),
    ("甲方：[甲方姓名]及李四。", "甲方：[甲方姓名]及[姓名1]。"),
    ("地址：北京市朝阳区云路8号\u0085201室", "地址：北京市[详细地址]"),

    ("甲方将位于北京市朝阳区云墨路88号星辰花园3号楼2单元501室的房屋出租给乙方居住使用",
     "甲方将位于北京市[详细地址]的房屋出租给乙方居住使用"),
    *(("地址：北京市朝阳区云路8号"+tail, "地址：北京市[详细地址]"+tail)
      for tail in ("交房日期为2026年9月1日。", "房屋出租给乙方", "租给乙方居住使用", "出租给乙方",
                   "入住日期待定", "产权归甲方", "违约责任另计", "押金5000元", "租金2800元/月")),
    *((f"甲方：张三{sep}李四。", f"甲方：[姓名1]{sep}[姓名2]。") for sep in SEPARATORS),
    ("甲方：张三及李四，王五/赵六与陈七；林八。", "甲方：[姓名1]及[姓名2]，[姓名3]/[姓名4]与[姓名5]；[姓名6]。"),
    ("甲方：张三，按期维修。", "甲方：[甲方姓名]，按期维修。"),
    ("甲方：张三，乙方：李四。", "甲方：[甲方姓名]，乙方：[乙方姓名]。"),
    *(("证件："+digits, "证件："+"***"*(ids+phones)) for digits, ids, phones in RUNS),
    *(("订单编号："+ "0"*n, "订单编号："+ "0"*n) for n in (30, 33, 36, 47)),
    ("地址：云 路 8 号", "地址：[详细地址]"),
    *((f"🏠地址：北京市朝阳区云路8号{gap}201室", "🏠地址：北京市[详细地址]") for gap in SPACES),
    ("地址：北京市朝阳区云路8号\u20033幢\u2007201室交房日期待定", "地址：北京市[详细地址]交房日期待定"),

    ("甲方：张三 联系人：李四", "甲方：[甲方姓名] 联系人：[姓名1]"),
    ("甲方：张三 收款人：李四", "甲方：[甲方姓名] 收款人：[姓名1]"),
    ("甲方：张三、另行通知。", "甲方：[甲方姓名]、另行通知。"),
    ("地址：北京市朝阳区云路8号\nA栋\n201室", "地址：北京市[详细地址]"),
    ("地址：江苏省\n苏州市\n昆山市中山路8号", "地址：江苏省\n苏州市\n[详细地址]"),
    ("地址：北京市朝阳区云路8号\n3栋\n2单元\n8楼\n201室", "地址：北京市[详细地址]"),
    ("甲方：张三和李四。张三通知李四。", "甲方：[姓名1]和[姓名2]。[姓名1]通知[姓名2]。"),

    *((text, text) for text in NORMAL),
    *((f"甲方：张三{sep}李四。", f"甲方：[姓名1]{sep}[姓名2]。") for sep in ("、", "和", " ")),
    ("甲方：阿依努尔·买买提。", "甲方：[甲方姓名]。"),
    ("甲\u200b方：张\u200b三", "甲\u200b方：[甲方姓名]"),
    ("地\u200b址：北京市朝\u200b阳区云路8号。", "地\u200b址：北京市[详细地址]。"),
    ("地址：\n北京市朝阳区云路8号。", "地址：\n北京市[详细地址]。"),
    ("地址：北京市\n朝阳区\n云路8号。", "地址：北京市\n[详细地址]。"),
    ("地址：北京市朝阳区云路8号\n3栋\n201室，面积68平方米。",
     "地址：北京市[详细地址]，面积68平方米。"),
    ("地址：北京市朝阳区"+"云"*96+"路8号", "地址：北京市[详细地址]"),
    ("地址：昆山市中山路8号", "地址：[详细地址]"),
    ("地址：江苏省昆山市中山路8号", "地址：江苏省[详细地址]"),
    ("地址：浙江省义乌市稠州北路8号", "地址：浙江省[详细地址]"),
    ("地址：重庆市合成区云路8号", "地址：重庆市[详细地址]"),
    ("地址：杭州市合成区云路8号", "地址：杭州市[详细地址]"),
    *(("地址：北京市朝阳区云路8号"+tail, "地址：北京市[详细地址]"+tail)
      for tail in ("附件一：交割清单", "期限自2026年9月1日起算。", "交付日期为2026年9月1日。")),
    ("证件：00000000000000000X10000000001", "证件：******"),
    ("证件："+"00000000000000000X"*2, "证件：******"),
    ("证件："+"0"*36, "证件：******"),
    ("订单："+"1"*36, "订单："+"1"*36),

    ("地址：北京市星纸区云墨路8号 10000000001", "地址：北京市[详细地址] ***"),
    ("房屋位于北京市星纸区云墨路８号６８平方米", "房屋位于北京市[详细地址]６８平方米"),
    ("地址：北京市星纸区云墨路8号自2026-09-01起租", "地址：北京市[详细地址]自2026-09-01起租"),
    ("甲方：沈星。乙方：沈星。", "甲方：[姓名1]。乙方：[姓名1]。"),
    ("甲方：沈星。甲方：苏小禾。", "甲方：[姓名1]。甲方：[姓名2]。"),
    ("甲方：应支付。乙方：房东。", "甲方：应支付。乙方：房东。"),
    ("甲方：押金5000元。乙方：租金3000元。", "甲方：押金5000元。乙方：租金3000元。"),
    ("房屋地址：北京市\r\n星纸区云墨路8号", "房屋地址：北京市\r\n[详细地址]"),
    ("甲方：出租方。乙方：按月支付。", "甲方：出租方。乙方：按月支付。"),
]
NODE = """
const fs=require('node:fs'),assert=require('node:assert/strict');
const html=fs.readFileSync('frontend-web/index.html','utf8');
const {policy,inputs}=JSON.parse(fs.readFileSync(0,'utf8'));
const start=html.indexOf('function compilePrivacyPolicy(policy)');
const end=html.indexOf('function queueEditorMask',start);
const bootstrap=html.split('let privacyRules=compilePrivacyPolicy(')[1].split(');')[0];
assert.deepEqual(JSON.parse(bootstrap),policy);
const {redact,maskedOffset}=new Function('policy',html.slice(start,end)+
  ';const privacyRules=compilePrivacyPolicy(policy);return {redact,maskedOffset};')(policy);
function scan(text){
  const r=redact(text);
  return {safe_text:r.text,spans:r.spans,counts:r.counts};
}
process.stdout.write(JSON.stringify(inputs.map(({input,caret_utf16=[]})=>{
  const r=scan(input);
  return [r,scan(r.safe_text),caret_utf16.map(([p])=>maskedOffset(input,r.spans,p))];
})));
"""


def budget_text(case):
    return "租" * case["repeat"] + case["suffix"]


@pytest.fixture(scope="module")
def browser():
    rows = DATA["cases"] + [dict(id=c["id"], input=budget_text(c)) for c in DATA["budgets"]]
    rows.extend(dict(id=f"extra/{i}", input=text) for i, (text, _) in enumerate(BOUNDARIES))
    rows.extend(dict(id=f"blocked/{i}", input=text) for i, text in enumerate(BLOCKED_RUNS))
    result = subprocess.run(["node", "-e", NODE], cwd=ROOT, check=True, capture_output=True,
                            input=json.dumps(dict(policy=privacy_policy(), inputs=rows)),
                            text=True, encoding="utf8", timeout=20)
    return dict(zip([c["id"] for c in rows], json.loads(result.stdout), strict=True))


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def compare(browser, key, text):
    report = redact_report(text)
    js, again, positions = browser[key]
    assert canonical(js) == canonical(report)
    safe = report["safe_text"]
    assert again == redact_report(safe) == dict(safe_text=safe, spans=[], counts=dict.fromkeys(report["counts"], 0))
    assert not unsafe_egress(safe) and not unsafe_output(safe)
    return report, positions


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda c: c["id"])
def test_snapshot(case, browser):
    report, positions = compare(browser, case["id"], case["input"])
    assert report == {key: case[key] for key in report}
    assert positions == [end for _, end in case.get("caret_utf16", [])]
    for fact in case.get("preserve", []):
        assert case["input"].count(fact) == report["safe_text"].count(fact) > 0


@pytest.mark.parametrize("case", DATA["guards"], ids=lambda c: c["id"])
def test_guard(case):
    guard = unsafe_output if case["id"].startswith("output/") else unsafe_egress
    assert guard(case["text"]) is not case["allow"]
    if guard is unsafe_egress:
        messages = [SimpleNamespace(content="核对租赁合同"), SimpleNamespace(
            content=json.dumps({"data": [{"nested": case["text"]}]}))]
        if case["allow"]:
            validate_model_messages(messages)
        else:
            with pytest.raises(ValueError, match="unsafe model"):
                validate_model_messages(messages)


@pytest.mark.parametrize("case", DATA["budgets"], ids=lambda c: c["id"])
def test_visible_budget(case, browser):
    raw = budget_text(case)
    report, _ = compare(browser, case["id"], raw)
    safe = report["safe_text"]
    assert safe == "租" * case["repeat"] + case["safe_suffix"]
    assert len(safe) + case["other_answer_length"] == case["expected_total"]
    field = case["field"]
    if field == "contract_text":
        url, schema, body = "/api/review/analyze-detailed", ReviewRequest, {field: raw}
    elif field in ("answer.text", "goal_text"):
        url, schema = "/api/review/proposal", ProposalRequest
        body = dict(review_context_id="a"*32, clause_id="C-01", draft_request_id="fixture",
                    goal_text=raw if field == "goal_text" else "租",
                    answers=[dict(question_id="q_"+"a"*32,
                                  text=raw if field == "answer.text" else "租"*case["other_answer_length"])])
    else:
        url, schema = "/api/negotiation/analyze-quote", QuoteRequest
        body = dict(request_id="fixture", contract_text="租赁合同约定每月支付租金。", landlord_quote="原话")
        body[field] = raw
    with TestClient(app) as client:
        response = client.post(url, headers={"X-Interaction-Version": "4"}, json=body)
        assert response.status_code == case["first_http"]
        assert response.headers["cache-control"] == "no-store"
        detail = response.json()["detail"]
        assert detail["code"] == "PRIVACY_PREVIEW_REQUIRED"
        assert len(detail["fields"]) == 1
        preview = detail["fields"][0]
        assert {key: preview[key] for key in report} == report
        if field == "answer.text":
            assert preview["index"] == 0 and preview["question_id"] == body["answers"][0]["question_id"]
            body["answers"][0]["text"] = safe
        else:
            body[field] = safe
        if case["within_budget_after_preview"]:
            schema.model_validate(body)
        else:
            with pytest.raises(ValidationError):
                schema.model_validate(body)
            assert client.post(url, headers={"X-Interaction-Version": "4"}, json=body).status_code == 422


def test_legacy_types():
    assert mask_sensitive_text("甲方：沈星。电话：10000000001，地址：北京市星纸区云墨路8号。") == (
        "甲方：[甲方姓名]。电话：[手机号]，地址：北京市[详细地址]。")


@pytest.mark.parametrize("index", range(len(BOUNDARIES)))
def test_extra_boundaries(index, browser):
    raw, expected = BOUNDARIES[index]
    report, _ = compare(browser, f"extra/{index}", raw)
    assert report["safe_text"] == expected


def test_egress_does_not_send(monkeypatch):
    monkeypatch.setattr("backend.app.services.embedding.post_embeddings",
                        lambda *a, **kw: pytest.fail("unexpected network attempt"))
    engine = SiliconFlowEmbeddings(base_url="https://fixture.invalid", model="offline", api_key="test-privacy-offline")
    with pytest.raises(ValueError, match="unsafe"):
        engine.embed_documents(["甲方：沈星"])
    with pytest.raises(ValueError, match="unsafe"):
        validate_model_messages([SimpleNamespace(content="核对合同"),
                                 SimpleNamespace(content=json.dumps({"nested": [{"姓名": "沈星"}]}))])

@pytest.mark.parametrize("key", ["甲方姓名", "乙方姓名", "出租人（甲方）", "出租人", "承租人",
                                 "收款人", "甲方", "乙方", "联系人", "姓名", "签字", "承租方(乙方)",
                                 "通讯地址", "地址", "住址", "联系地址", "房屋地址", "住所地"])
def test_structured_egress(key):
    address = "址" in key or "住所" in key
    value = "北京市朝阳区云路8号" if address else "张三"
    for payload in ({key: value}, {key: [[value]]}, {"raw": json.dumps({key: [value]})}):
        raw = json.dumps(payload, ensure_ascii=False)
        assert unsafe_egress(raw)
        with pytest.raises(ValueError, match="unsafe model"):
            validate_model_messages([SimpleNamespace(content="核对合同"), SimpleNamespace(content=raw)])
    assert not unsafe_egress(json.dumps({key: ["北京市[详细地址]" if address else "[姓名1]"]}))


@pytest.mark.parametrize("text", NORMAL)
def test_normal_output_validators(text):
    from backend.app.services.graph import validate_response
    from backend.app.services.proposal import validate_proposal
    from backend.app.services.quote_output_guard import validate_quote
    from test_quote_analysis import request, draft, evidence_pack
    from test_review_audit import finding, CONTRACT
    from test_proposal import GOOD

    assert not unsafe_output(text)
    validate_response(json.dumps([finding(explanation=text)]), CONTRACT, {"LAW-716"})
    validate_proposal(json.dumps(dict(GOOD, proposed_message=text)), {"LAW-716": SimpleNamespace(article_no="第七百一十六条")})
    req, result = request(), draft()
    result["breakdown"]["analysis"] = text
    validate_quote(json.dumps(result), req, evidence_pack(req))


@pytest.mark.parametrize("text", ["甲方：[甲方姓名]、李四。", "甲方：[甲方姓名]·买买提。",
                                  "地址：北京市[详细地址]云云云路8号", "地址：北京市[详细地址]\n201室",
                                  "地址：北京市朝阳区"+"云"*600+"路8号"])
def test_reject_incomplete_masks(text):
    assert unsafe_egress(text)
    if "云"*600 in text:
        assert redact_report(text)["safe_text"] == text


@pytest.mark.parametrize("sep", SEPARATORS)
def test_mixed_separator_guard(sep):
    for label in ("甲方：张三", "甲方：[甲方姓名]", "[甲方姓名]"):
        text = f"{label}{sep}李四。"
        assert unsafe_egress(text) and unsafe_output(text)
    payload = {"deep": [[{"raw": [json.dumps({"甲方": [f"张三{sep}李四"]}, ensure_ascii=False)]}]]}
    assert unsafe_egress(payload)
    assert unsafe_egress(json.dumps(payload))
    with pytest.raises(ValueError, match="unsafe model"):
        validate_model_messages([SimpleNamespace(content="核对合同"), SimpleNamespace(content=json.dumps(payload))])


@pytest.mark.parametrize("digits,ids,phones", RUNS)
def test_run_kinds(digits, ids, phones):
    text = "证件："+digits
    assert unsafe_egress(text) and unsafe_output(text)
    assert [s["kind"] for s in redact_report(text)["spans"]] == ["id"]*ids + ["phone"]*phones


@pytest.mark.parametrize("index", range(len(BLOCKED_RUNS)))
def test_unknown_run(index, browser):
    text = BLOCKED_RUNS[index]
    js = browser[f"blocked/{index}"][0]
    assert js == redact_report(text)
    assert js["safe_text"] == text and not js["spans"]
    assert unsafe_egress(text) and unsafe_output(text)


@pytest.mark.parametrize("space", SPACES)
def test_address_gap_guard(space):
    for suffix in ("3幢", "201室", "3 幢", "2 单元"):
        value = "北京市[详细地址]" + space + suffix
        assert unsafe_egress(value) and unsafe_output(value)
    text = "🏠地址：北京市朝阳区云路8号" + space + "201室"
    assert redact_report(text)["spans"] == [
        dict(start=7, end=len(text), kind="address", replacement="[详细地址]")]
