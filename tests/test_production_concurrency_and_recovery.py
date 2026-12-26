"""Production Release-Gate Tests: 10-User Concurrency, Cold-Cache Recovery & DB-Error Fail-Closed."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from artemis.memory.database import DatabaseManager
from backend.memory.context_builder import ContextBuilder


def test_context_builder_db_error_list_tasks_is_fail_closed(tmp_path):
    """If store.list_tasks() raises an exception, ContextBuilder must suppress summary (fail-closed)."""
    dm = DatabaseManager(database_url=f"sqlite:///{tmp_path / 'cb_err.db'}")
    store = dm.memory_store
    user = store.get_or_create_user("err_buyer")
    conv = store.create_conversation(user["id"], title="Err Conv")
    task = store.create_task(conv["id"], user["id"], search_query="Laptop Bag")
    store.append_message(conv["id"], "USER", "I want a Laptop Bag", task_id=task["id"])
    builder = ContextBuilder(store)
    with patch.object(store, "get_latest_summary", return_value={"summary_text": "Sensitive previous product summary"}), \
         patch.object(store, "list_tasks", side_effect=RuntimeError("DB timeout")):
        ctx = builder.build(user["id"], conv["id"], task_id=task["id"], current_message="Nylon").to_dict()
    assert ctx["summary"] == ""
    assert ctx["summary_task_id"] is None


def test_10_simultaneous_users_multi_product_isolation(tmp_path):
    """10 concurrent buyers running multi-product journeys must have zero cross-user or cross-task leakage."""
    dm = DatabaseManager(database_url=f"sqlite:///{tmp_path / 'concurrent_10.db'}")
    store = dm.memory_store

    def run_buyer_journey(idx: int):
        ext_uid = f"concurrent_buyer_{idx}"
        user = store.get_or_create_user(ext_uid)
        conv = store.create_conversation(user["id"], title=f"Buyer {idx}")

        # Task 1: Unique product A
        t_a = store.create_task(conv["id"], user["id"], search_query=f"Laptop Bag {idx}", category_id="31519")
        store.update_task_state(t_a["id"], requirements={"material": f"Nylon_{idx}", "size": f"{13 + (idx % 3)} in"})
        store.append_message(conv["id"], "USER", f"Buyer {idx} wants Nylon_{idx} Laptop Bag", task_id=t_a["id"])
        store.record_selected_products(
            t_a["id"], [{"itemId": f"v1|bag_{idx}|0", "title": f"Bag {idx}", "price": {"value": "29.99"}}]
        )
        store.update_task(t_a["id"], {"status": "PAUSED"})

        # Task 2: Unique product B
        t_b = store.create_task(conv["id"], user["id"], search_query=f"Running Shoes {idx}", category_id="15709")
        store.update_task_state(t_b["id"], requirements={"intended_use": f"running_{idx}"}, budget=float(70 + idx))
        store.append_message(conv["id"], "USER", f"Buyer {idx} wants running_{idx} shoes", task_id=t_b["id"])
        store.record_selected_products(
            t_b["id"], [{"itemId": f"v1|shoe_{idx}|0", "title": f"Shoe {idx}", "price": {"value": "69.99"}}]
        )

        builder = ContextBuilder(store)
        ctx_b = builder.build(user["id"], conv["id"], task_id=t_b["id"], current_message="check").to_dict()
        blob_b = str(ctx_b).lower()
        assert f"running_{idx}" in blob_b
        assert f"nylon_{idx}" not in blob_b
        assert f"bag_{idx}" not in blob_b
        for other in range(10):
            if other != idx:
                assert f"buyer {other}" not in blob_b
                assert f"shoe_{other}" not in blob_b

        # Resume Task 1
        ctx_a = builder.build(user["id"], conv["id"], task_id=t_a["id"], current_message="resume").to_dict()
        blob_a = str(ctx_a).lower()
        assert f"nylon_{idx}" in blob_a
        assert f"running_{idx}" not in blob_a
        assert f"shoe_{idx}" not in blob_a
        return True

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(run_buyer_journey, range(10)))
    assert results == [True] * 10


def test_cold_cache_recovery_restores_full_state_from_persistent_db(tmp_path):
    """After a cold cache / Redis flush, ContextBuilder restores full task constraints & products from DB."""
    db_url = f"sqlite:///{tmp_path / 'cold_recovery.db'}"
    dm1 = DatabaseManager(database_url=db_url)
    store1 = dm1.memory_store
    user = store1.get_or_create_user("recovery_buyer")
    conv = store1.create_conversation(user["id"], title="Recovery Session")
    task = store1.create_task(conv["id"], user["id"], search_query="Laptop Bag", category_id="31519")
    store1.update_task_state(
        task["id"],
        requirements={"compatible_laptop_size": "13 inch", "material": "Nylon"},
        budget=45.0,
    )
    store1.append_message(conv["id"], "USER", "13 inch Nylon Laptop Bag under $45", task_id=task["id"])
    store1.record_selected_products(
        task["id"], [{"itemId": "v1|rec_001|0", "title": "13in Nylon Backpack", "price": {"value": "39.00"}}]
    )

    # Simulate cold restart + empty cache (brand new DatabaseManager instance, no Redis hit)
    dm2 = DatabaseManager(database_url=db_url)
    store2 = dm2.memory_store
    ctx = ContextBuilder(store2).build(user["id"], conv["id"], task_id=task["id"], current_message="compare").to_dict()

    assert ctx["active_task_id"] == task["id"]
    reqs = ctx["task_state"]["requirements"]
    assert reqs["compatible_laptop_size"] == "13 inch"
    assert reqs["material"] == "Nylon"
    assert len(ctx["selected_products"]) == 1
    assert ctx["selected_products"][0]["item_id"] == "v1|rec_001|0"
    assert len(ctx["recent_messages"]) == 1
