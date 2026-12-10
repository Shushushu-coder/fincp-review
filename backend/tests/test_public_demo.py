from fastapi.testclient import TestClient

from app.main import create_app


def test_public_demo_replays_only_the_trusted_preset_and_isolates_visitors():
    app = create_app(public_demo=True)
    with TestClient(app, base_url="https://testserver") as visitor:
        bootstrap = visitor.get("/api/bootstrap")
        sample = bootstrap.json()["preset_samples"][0]
        assert bootstrap.json()["public_demo"]
        assert "Secure" in bootstrap.headers["set-cookie"]
        assert visitor.get("/api/settings/ai").status_code == 403
        assert visitor.put("/api/settings/ai", json={}).status_code == 403
        assert visitor.post("/api/settings/ai/test", json={}).status_code == 403

        payload = {
            "title": "Ignored title",
            "source_type": "preset_sample",
            "preset_sample_code": sample["sample_code"],
            "materials": [{"content_text": "The public client cannot replace the replay input."}],
        }
        response = visitor.post("/api/submissions/audit", json=payload)
        assert response.status_code == 200
        audit = response.json()
        execution = audit["execution"]["execution_id"]
        finding = audit["findings"][0]["finding_id"]
        assert audit["execution"]["response_model"] == "demo-replay"
        assert not audit["execution"]["degraded_mode"]
        assert audit["submission"]["title"] == sample["title"]
        assert any(item["finding_type"] == "needs_evidence" for item in audit["findings"])
        copilot = visitor.post(
            f"/api/executions/{execution}/copilot",
            json={"prompt": "复核建议", "focused_finding_id": finding},
        ).json()
        assert copilot["target_finding_id"] == finding
        assert "预置研判示例" in copilot["reply_markdown"]

        other = TestClient(app, base_url="https://testserver")
        other.get("/api/bootstrap")
        assert other.get("/api/sessions").json() == {"sessions": []}
        assert other.get(f"/api/executions/{execution}").status_code == 404
        assert other.post(f"/api/executions/{execution}/opinion", json={}).status_code == 404
        assert other.patch(
            f"/api/findings/{finding}/adjudicate",
            json={"decision": "accepted", "expected_version": 1},
        ).status_code == 404
        assert visitor.get(f"/api/executions/{execution}").status_code == 200

        payload["source_type"] = "paste"
        payload["materials"] = [{"content_text": "本行自营消费贷款开放线上申请，低门槛、秒到账，借款流程以手机银行页面为准。"}]
        ruled = visitor.post("/api/submissions/audit", json=payload).json()
        assert not ruled["execution"]["degraded_mode"]
        assert ruled["execution"]["requested_model"] == "none"
        assert ruled["execution"]["response_model"] is None
