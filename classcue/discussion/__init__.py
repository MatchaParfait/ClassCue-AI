"""Shared discussion rules and the entry point for saved questions.

讨论的共同约定与已保存单题的读取入口。
"""


def study_snapshot(store, library_id: str, question_id: str) -> dict:
    # Clip operations can use the same bridge without loading the question adapter.
    from classcue.discussion.question_source import build_study_snapshot

    return build_study_snapshot(store, library_id, question_id)
