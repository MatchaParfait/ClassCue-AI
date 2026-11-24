"""Build discussion snapshots and read versions for saved study questions.

构造已保存单题的讨论快照，读取题目版本以复用已有讨论。
"""

import base64
import hashlib
from io import BytesIO

from classcue.discussion.shared import BridgeFailure

MAX_CONTENT_BYTES = 20 * 1024 * 1024


def study_question_version(store, question_id: str) -> int:
    from classcue.study_courses import StudyCourseStore

    return StudyCourseStore(store).question(question_id)["version"]


def build_study_snapshot(store, library_id: str, question_id: str) -> dict:
    try:
        from classcue.study_materials import StudyMaterialStore
    except ImportError:
        raise BridgeFailure("study_unavailable", "请先合入资料阅读模块，再使用已保存的题目") from None
    materials = StudyMaterialStore(store)
    from classcue.study_courses import StudyCourseStore
    question = StudyCourseStore(store).question(question_id)
    if question["source_kind"] == "video":
        from classcue.question_captures import QuestionCaptures
        captures = QuestionCaptures(store)
        image = captures.path(question["capture_id"]).read_bytes()
        capture = captures.get(question["marker_id"], question["capture_id"])
        if hashlib.sha256(image).hexdigest() != capture["image_hash"]:
            raise ValueError("视频题图内容已变化，请重新保存题图")
        content = [
            {"type": "image", "media_type": question["mime_type"],
             "data": base64.b64encode(image).decode("ascii")},
        ]
        return {"library_id": library_id, "course_id": question["course_id"],
                "course_name": question["course_name"], "question_id": question_id,
                "document_id": f"video-{question['video_id']}", "source_kind": "video",
                "content_version": question["version"], "title": question["title"],
                "source": question["source_name"], "content": content}
    document = materials.document(question["document_id"])
    content = []
    for region in question["regions"]:
        block = region["block"]
        if block["kind"] in {"pdf_page", "image"}:
            with materials.region_image(question["document_id"], block["id"], region["bbox"]) as image:
                output = BytesIO()
                image.save(output, format="PNG")
            content.append({"type": "image", "media_type": "image/png",
                            "data": base64.b64encode(output.getvalue()).decode("ascii")})
        elif block["kind"] == "markdown":
            text = block.get("text", "")[region["start"]:region["end"]]
            if not text.strip():
                raise BridgeFailure("empty_question", "所选题目没有可发送的内容")
            supplements = [r for r in question["regions"] if r["block"].get("supplement")]
            if block.get("has_missing_images") and not supplements:
                raise BridgeFailure("missing_image", "题目含缺失图片，请先在资料中补齐题图")
            content.append({"type": "text", "text": text})
        else:
            raise BridgeFailure("unsupported_block", "此题目来源暂不能发送")
    if not content:
        raise BridgeFailure("empty_question", "请先在资料中选择一道完整题目")
    if len(content) > 24 or sum(len(p.get("text", "").encode("utf-8")) +
                              len(p.get("data", "")) * 3 // 4 for p in content) > MAX_CONTENT_BYTES:
        raise BridgeFailure("content_too_large", "单题内容不能超过 20 MB 或 24 个片段，请缩小题图范围")
    return {"library_id": library_id, "question_id": question_id,
            "course_id": question["course_id"], "course_name": question["course_name"], "source_kind": "document",
            "document_id": question["document_id"], "content_version": question["version"],
            "title": question.get("title", ""), "source": document["name"], "content": content}
