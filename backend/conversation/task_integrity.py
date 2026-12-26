"""Task identity checks with no network calls or mutable session dependencies."""
import re


def distinct_product(previous: str, incoming: str) -> bool:
    """Compare product heads before brand/model comparison strips them away."""
    from backend.conversation.task_resolver import TaskResolver

    # If incoming is an intended use, workload context, or pronoun reference, not a distinct product
    incoming_low = str(incoming or "").strip().lower()
    if re.match(r"^(?:it|this|that|them|these|those)\b", incoming_low) or re.search(
        r"\b(?:university\s+work|college|school|office\s+work|study|gaming|coding|programming|workload|intended\s+use|casual\s+use)\b",
        incoming_low,
    ):
        return False

    old = TaskResolver._extract_product_objective(previous or "", previous or "")
    new = TaskResolver._extract_product_objective(incoming or "", incoming or "")
    if new.get("intended_use") and not new.get("core_product"):
        return False
    # These inputs are product labels, not answers to a usage question. The
    # conversational parser otherwise treats "trail running shoes" as a purpose.
    if previous and not old.get("core_product"):
        label = "find " + previous
        old = TaskResolver._extract_product_objective(label, label)
    if incoming and not new.get("core_product"):
        label = "find " + incoming
        new = TaskResolver._extract_product_objective(label, label)
    old_head, new_head = old.get("head_noun"), new.get("head_noun")
    workload_nouns = frozenset({"work", "workload", "study", "use", "tasks", "task", "school", "college", "university", "gaming", "coding", "purpose", "job"})
    ignored = TaskResolver.ATTRIBUTE_NOUNS | TaskResolver.GENERIC_PLACEHOLDERS | workload_nouns
    if new_head in ignored or not new.get("core_product"):
        return False
    if old_head and new_head and old_head != new_head:
        return True
    return TaskResolver.is_distinct_product_objective(previous, incoming)


def clean_product_label(value: str) -> str:
    """Remove commercial constraints from a display identity, preserving attributes."""
    text = re.sub(
        r"\b(?:under|below|less\s+than|at\s+most|over|above|at\s+least|around|budget|price)"
        r"\s*[$£€¥₹]?\s*\d+(?:\.\d+)?\b", "", str(value or ""), flags=re.I,
    )
    return re.sub(r"\s+", " ", text).strip(" .!?,;")


def validate_task_identity(task, state):
    from backend.storage.shopping_state import StateConflict

    if state.get("current_task_id") not in (None, task["id"]):
        raise StateConflict("Intent state belongs to a different shopping task")
    
    task_cat_name = (task.get("resolved_category_name") or task.get("category_name") or "").strip().lower()
    state_cat_name = (state.get("product_category") or state.get("category_name") or "").strip().lower()

    # Prioritize comparing specific search queries / product texts
    previous = (task.get("search_query") or task_cat_name).strip()
    incoming = (state.get("search_query") or state.get("product") or state_cat_name).strip()

    # If incoming matches the task's own category name, it is valid within this task
    if incoming and task_cat_name and incoming.lower() == task_cat_name:
        return

    if previous and incoming and distinct_product(previous, incoming):
        raise StateConflict("A different product requires a separate shopping task")
