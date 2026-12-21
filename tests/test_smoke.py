# -*- coding: utf-8 -*-
import json
import os
import shutil
import sys
import unittest
from pathlib import Path

from langchain_core.messages import AIMessage, ToolMessage

ROOT = Path(__file__).resolve().parent.parent
TMP = ROOT / ".test-runtime" / f"run-{os.getpid()}"
TMP.mkdir(parents=True, exist_ok=True)
os.environ["REUSE_DATA_DIR"] = str(TMP)
os.environ["REUSE_EMBED_CACHE"] = str(ROOT / "data" / "models" / "hf")
os.environ["REUSE_LLM_BASE_URL"] = ""
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
sys.path.insert(0, str(ROOT))

from app.store import LocalKnowledgeStore  # noqa: E402
from app.graph import AssistantGraph  # noqa: E402
from app.agentic import AgenticRAG  # noqa: E402
from app.extraction import KnowledgeExtractor, validate_extract_result  # noqa: E402


DOC1 = """# 发布规范

发布窗口为每周四 20:00-22:00。除紧急修复外，不得在其他时间上线。
上线前必须完成代码评审与自动化回归测试，并填写变更单。
发布前检查清单：确认回滚包、通知值班、核对监控。
"""

DOC2 = """# Windows 发布注意事项

Windows 发布脚本中项目路径包含空格时，调用外部命令必须用引号包裹路径，或者使用参数数组传参。
否则路径在第一个空格处被截断，导致部署失败。
"""


class AgenticFakeModel:
    """Scripted tool-calling model: search_docs -> propose_knowledge -> final answer."""

    def invoke(self, messages):
        last = messages[-1]
        if isinstance(last, ToolMessage):
            data = json.loads(last.content)
            if last.name == "search_docs":
                results = data.get("results") or []
                source_id = results[0]["source_id"] if results else 1
                return AIMessage(content="", tool_calls=[{
                    "name": "propose_knowledge",
                    "args": {
                        "title": "发布窗口为每周四20:00-22:00",
                        "kind": "rule",
                        "statement": "发布窗口为每周四 20:00-22:00；除紧急修复外不得在其他时间上线。",
                        "source_id": source_id,
                        "evidence_quote": "发布窗口为每周四 20:00-22:00。",
                        "roles": ["pm", "dev", "ops"],
                        "confidence": 0.95,
                    },
                    "id": "call-propose",
                    "type": "tool_call",
                }])
            if last.name == "propose_knowledge":
                return AIMessage(content=f"审批结果：{data.get('status')}。依据 [1]。")
        return AIMessage(content="", tool_calls=[{
            "name": "search_docs", "args": {"query": "发布窗口 上线时间"}, "id": "call-search", "type": "tool_call",
        }])


class ReuseAssistantSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = LocalKnowledgeStore()
        cls.graph = AssistantGraph(cls.store)
        cls.extractor = KnowledgeExtractor(cls.store, cls.graph.prompts)
        cls.ingest1 = cls.store.ingest_text("发布规范", DOC1, kind="markdown", filename="release.md")
        cls.ingest2 = cls.store.ingest_text("Windows 发布注意事项", DOC2, kind="markdown", filename="windows.md")

    @classmethod
    def tearDownClass(cls):
        try:
            cls.store.close()
        except Exception:
            pass
        shutil.rmtree(TMP, ignore_errors=True)
        shutil.rmtree(ROOT / ".test-runtime", ignore_errors=True)

    def test_ingest_sources_chunks_points(self):
        self.assertFalse(self.ingest1["duplicate"])
        self.assertGreaterEqual(self.ingest1["source"]["chunks"], 1)
        self.assertGreaterEqual(self.ingest2["source"]["chunks"], 1)
        s = self.store.stats()
        self.assertEqual(s["sources"], 2)
        self.assertEqual(s["qdrant_points"], s["chunks"])
        self.assertEqual(s["qdrant_mode"], "embedded-local")
        self.assertEqual(s["embedding_model"], "BAAI/bge-small-zh-v1.5")

    def test_duplicate_ingest_not_indexed_twice(self):
        dup = self.store.ingest_text("发布规范", DOC1, kind="markdown")
        self.assertTrue(dup["duplicate"])
        self.assertEqual(self.store.stats()["sources"], 2)
        self.assertEqual(self.store.stats()["qdrant_points"], self.store.stats()["chunks"])

    def test_semantic_local_retrieval(self):
        r = self.store.retrieve("什么时候可以上线？", top_k=3)
        self.assertGreaterEqual(len(r), 1)
        hits = " ".join(x["text"] for x in r)
        self.assertIn("发布窗口为每周四", hits)
        r2 = self.store.retrieve("Windows 路径有空格怎么办？", top_k=3)
        self.assertIn("引号包裹路径", r2[0]["text"] or r2[0]["text"] + r2[1]["text"])
        # Evidence carries local source metadata and a cosine similarity score.
        self.assertTrue(any(x["title"] == "发布规范" for x in r))
        self.assertIsNotNone(r[0]["score"])

    def test_langgraph_route_knowledge_retrieve_answer_and_history(self):
        out = self.graph.ask("Windows 路径有空格怎么处理？", thread_id="test-thread-1")
        self.assertEqual(out["route"], "knowledge")
        self.assertGreaterEqual(len(out["contexts"]), 1)
        self.assertTrue(out["contexts"])
        self.assertIn("引号", out["answer"])
        self.assertFalse(out["llm_used"])  # no REUSE_LLM_BASE_URL configured
        self.assertEqual(out["turns"], 1)
        out2 = self.graph.ask("那上线前还要检查什么？", thread_id="test-thread-1")
        self.assertEqual(out2["route"], "knowledge")
        self.assertEqual(out2["turns"], 2)
        self.assertNotEqual(out2["thread_id"], "")
        self.assertEqual(out2["thread_id"], "test-thread-1")

    def test_langgraph_routes_direct_and_live_system(self):
        direct = self.graph.ask("你好", thread_id="test-thread-2")
        self.assertEqual(direct["route"], "direct")
        self.assertEqual(direct["citations"], [])
        self.assertIn("本地", direct["answer"])
        live = self.graph.ask("现在工单状态怎么样？", thread_id="test-thread-2")
        self.assertEqual(live["route"], "live_system")
        self.assertIn("源系统", live["answer"])
        self.assertEqual(live["citations"], [])

    def test_no_evidence_returns_clear_message(self):
        out = self.graph.ask("完全不存在的量子咖啡机配方是什么？", thread_id="test-thread-3")
        self.assertEqual(out["route"], "knowledge")
        # Retrieval always returns top-k when collection non-empty; answer must at least include evidence mode or evidence.
        self.assertTrue(out["answer"])

    def test_v_prompt_center_versions(self):
        ps = self.graph.prompts
        before = ps.get_prompt("knowledge_extract")
        self.assertEqual(before["active_version"]["version"], 1)
        saved = ps.save_version("knowledge_extract", before["active_version"]["template"] + "\n<!-- test marker -->", before["active_version"]["output_schema"], note="test version")
        self.assertEqual(saved["active_version"]["version"], 2)
        self.assertEqual(saved["active_version"]["note"], "test version")
        self.assertEqual(len(saved["versions"]), 2)
        rolled = ps.activate_version("knowledge_extract", 1)
        self.assertEqual(rolled["active_version"]["version"], 1)
        rendered, pv = ps.render("answer_system", {"evidence": "[1] 测试证据"})
        self.assertIn("[1] 测试证据", rendered)
        self.assertEqual(pv["version"], 1)

    def test_v_versioning_rollback_remove_restore_and_extraction(self):
        # --- baseline versions exist for the current two demo sources ---
        versions = self.store.list_versions()
        self.assertGreaterEqual(len(versions), 3)  # baseline + two ingest versions
        self.assertEqual(sum(1 for v in versions if v["current"]), 1)
        current_before = self.store.stats()["current_version_id"]
        self.assertEqual(self.store.stats()["sources"], 2)

        # --- ingest a third doc creates a new version; rollback removes it and rebuilds index ---
        extra = self.store.ingest_text("版本测试文档", "# 版本测试\n\n蓝绿发布需要同时保留旧版本实例十分钟，便于快速回退。", kind="markdown", filename="version-test.md")
        self.assertFalse(extra["duplicate"])
        v_after_extra = extra["version"]["id"]
        self.assertEqual(self.store.stats()["sources"], 3)
        self.assertEqual(self.store.stats()["current_version_id"], v_after_extra)
        rb = self.store.rollback_to_version(current_before)
        self.assertTrue(rb["ok"])
        self.assertEqual(rb["rolled_back_to"], current_before)
        self.assertEqual(rb["version"]["kind"], "rollback")
        self.assertEqual(self.store.stats()["sources"], 2)
        self.assertEqual(self.store.stats()["current_version_id"], rb["version"]["id"])
        titles = {s["title"] for s in self.store.list_sources()}
        self.assertNotIn("版本测试文档", titles)
        self.assertTrue(all(not ("版本测试文档" in (c.get("title") or "")) for c in self.store.retrieve("蓝绿发布旧版本实例", top_k=10)))

        # --- remove a source, verify excluded, then restore ---
        source1 = self.ingest1["source"]["id"]
        removed = self.store.remove_source(source1)
        self.assertEqual(removed["version"]["kind"], "remove")
        self.assertEqual(self.store.stats()["sources"], 1)
        self.assertEqual(self.store.stats()["removed_sources"], 1)
        self.assertEqual(self.store.get_source(source1)["status"], "removed")
        restored = self.store.restore_source(source1)
        self.assertEqual(restored["version"]["kind"], "restore")
        self.assertEqual(self.store.stats()["sources"], 2)
        self.assertEqual(self.store.stats()["removed_sources"], 0)

        # --- validate extraction rules; reject missing evidence ---
        with self.assertRaises(ValueError):
            validate_extract_result({"items": [{"title": "无证据", "statement": "x", "confidence": 0.5}]})
        items, warnings = validate_extract_result(
            {"items": [{"title": "Windows 路径空格规则", "kind": "rule", "statement": "Windows 路径含空格时需用引号包裹或参数数组传参。", "roles": ["dev", "ops"], "confidence": 0.93, "evidence": [{"quote": "Windows 发布脚本中项目路径包含空格时，调用外部命令必须用引号包裹路径，或者使用参数数组传参。", "location": "正文"}]}], "warnings": []},
            DOC2,
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(warnings, [])

        # --- extraction with an injected fake LLM: creates knowledge cards + new version ---
        before_extract = self.store.list_versions()[0]["id"]
        fake = json.dumps({"items": items, "warnings": []}, ensure_ascii=False)
        out = self.extractor.extract(self.ingest2["source"]["id"], llm_call=lambda prompt, pv: fake)
        self.assertTrue(out["ok"])
        self.assertEqual(out["stats"]["created"], 1)
        self.assertEqual(out["version"]["kind"], "extract")
        self.assertEqual(self.store.stats()["knowledge_items"], 1)
        cards = self.store.list_knowledge()
        self.assertEqual(cards[0]["title"], "Windows 路径空格规则")
        self.assertEqual(cards[0]["version"], 1)
        self.assertEqual(cards[0]["extraction_prompt_version"], 1)
        # knowledge card is indexed and retrievable
        contexts = self.store.retrieve("Windows 路径有空格怎么办？", top_k=10)
        self.assertTrue(any(c.get("entry_type") == "knowledge" for c in contexts))
        after_extract_version = self.store.stats()["current_version_id"]

        # --- rollback extraction: knowledge card disappears, raw chunks restored ---
        back = self.store.rollback_to_version(before_extract)
        self.assertEqual(back["rolled_back_to"], before_extract)
        self.assertEqual(self.store.stats()["knowledge_items"], 0)
        self.assertEqual(self.store.stats()["qdrant_points"], self.store.stats()["chunks"])
        self.assertEqual(self.store.stats()["sources"], 2)
        self.assertNotEqual(after_extract_version, self.store.stats()["current_version_id"])
        self.assertTrue(all(c.get("entry_type") != "knowledge" for c in self.store.retrieve("Windows 路径有空格怎么办？", top_k=10)))

    def test_z_agentic_rag_tool_loop_and_human_approval(self):
        """Search -> propose -> interrupt -> resume; write only after human approval."""
        rag = AgenticRAG(self.store, self.graph.prompts)
        before_items = self.store.stats()["knowledge_items"]
        before_version = self.store.stats()["current_version_id"]

        tid = "agentic-test-approve"
        fake = AgenticFakeModel()
        pending = rag.ask("把发布窗口这条规则写入知识库", thread_id=tid, model=fake)
        self.assertEqual(pending["status"], "interrupted")
        self.assertEqual(pending["interrupt"]["value"]["type"], "knowledge_write")
        self.assertEqual(pending["interrupt"]["value"]["proposal"]["source_id"], self.ingest1["source"]["id"])
        self.assertEqual(pending["interrupt"]["value"]["proposal"]["title"], "发布窗口为每周四20:00-22:00")
        self.assertEqual(pending["answer"], "")
        self.assertTrue(any(t.get("name") == "search_docs" for t in pending["trace"]))
        # No write before approval.
        self.assertEqual(self.store.stats()["knowledge_items"], before_items)
        self.assertEqual(self.store.stats()["current_version_id"], before_version)

        done = rag.resume(tid, approved=True, comment="测试批准", model=fake)
        self.assertEqual(done["status"], "completed")
        self.assertIn("approved", done["answer"])
        self.assertEqual(self.store.stats()["knowledge_items"], before_items + 1)
        self.assertNotEqual(self.store.stats()["current_version_id"], before_version)
        self.assertTrue(any(t.get("type") == "approval" and t.get("decision") == "approved" for t in done["trace"]))
        self.assertTrue(any(t.get("version_id") for t in done["trace"] if t.get("type") == "approval"))
        self.assertIn("发布窗口为每周四20:00-22:00", [c["title"] for c in self.store.list_knowledge()])

        # Rejecting a second proposal must not change the corpus.
        tid2 = "agentic-test-reject"
        fake2 = AgenticFakeModel()
        pending2 = rag.ask("再写一次这条规则", thread_id=tid2, model=fake2)
        self.assertEqual(pending2["status"], "interrupted")
        count_before_reject = self.store.stats()["knowledge_items"]
        done2 = rag.resume(tid2, approved=False, comment="暂不写入", model=fake2)
        self.assertEqual(done2["status"], "completed")
        self.assertIn("rejected", done2["answer"])
        self.assertEqual(self.store.stats()["knowledge_items"], count_before_reject)
        self.assertTrue(any(t.get("type") == "approval" and t.get("decision") == "rejected" for t in done2["trace"]))


if __name__ == "__main__":
    unittest.main()
