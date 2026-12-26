import pytest
from unittest.mock import MagicMock, AsyncMock, patch

from backend.conversation.interpreter import interpret_local, normalize_interpretation
from backend.conversation.semantic_arbiter import MultiSignalSemanticArbiter, ArbitrationAction
from backend.conversation.task_integrity import distinct_product
from artemis.ai.attribute_relevance import AttributeRelevanceEngine
from artemis.ai.conversational_advisor import ConversationalAdvisor, ProactiveProductEducationAdvisor
from backend.domain.contracts import Operation


class TestProactiveProductEducationFlow:
    """
    Comprehensive regression test suite for Proactive Product Education & Configuration Advisor
    and seamless task continuation across multi-turn shopping journeys.
    """

    def test_pronoun_and_workload_not_distinct_product(self):
        """'it for my university work' must not be classified as a distinct product from HP EliteBook."""
        assert not distinct_product("HP EliteBook", "it for my university work")
        assert not distinct_product("HP EliteBook Laptop", "it for university")
        assert not distinct_product("HP EliteBook", "this is for my study")
        assert not distinct_product("Nike Pegasus", "these are for marathon running")

    def test_semantic_arbiter_answers_pending_question(self):
        """User providing natural use-case answer must be classified as ANSWER_PENDING_QUESTION."""
        state = {
            "search_query": "HP EliteBook Laptop",
            "product_category": "PC Laptops & Netbooks",
            "pending_slot": {"slot_type": "purpose", "field": "use_case"},
            "pending_question": {"text": "What will you mainly be using your HP EliteBook Laptop for?"},
            "task_id": "task_hp_123",
            "state_version": 1,
        }
        result = MultiSignalSemanticArbiter.arbitrate_action("I need it for my university work.", active_task=state, pending_question=state.get("pending_question"))
        assert result.action == ArbitrationAction.ANSWER_PENDING_QUESTION

    def test_interpreter_routes_use_case_to_answer_slot(self):
        """Interpreter should recognize use-case followup as ANSWER_SLOT with 'same' topic relation."""
        state = {
            "search_query": "HP EliteBook",
            "pending_slot": {"slot_type": "purpose", "field": "use_case"},
        }
        res = interpret_local("I need it for my university work.", state)
        norm = normalize_interpretation("I need it for my university work.", res, state)
        assert norm.operation == Operation.ANSWER_SLOT
        assert norm.topic_relation == "same"

    def test_proactive_product_education_advisor_laptop(self):
        """HP EliteBook for university work must generate structured guidance covering CPU, RAM, SSD, Display, Battery, and Budget."""
        sample_items = [
            {"title": "HP EliteBook 840 G5 14\" i5-8350U 16GB RAM 256GB SSD", "price": {"value": "249.99"}, "condition": "Refurbished"},
            {"title": "HP EliteBook 840 G6 14\" i7-8665U 16GB RAM 512GB SSD", "price": {"value": "349.99"}, "condition": "Used"},
            {"title": "HP EliteBook 845 G8 Ryzen 7 32GB RAM 1TB SSD", "price": {"value": "599.99"}, "condition": "Open Box"},
        ]
        edu = ProactiveProductEducationAdvisor.advise(
            product="HP EliteBook Laptop",
            use_case="university work",
            items=sample_items,
        )

        speech = edu["speech_response"]
        assert "HP EliteBook" in speech
        assert "university work" in speech
        assert "Key options available in this category" in speech or "Current listings range" in speech
        assert "budget" in speech.lower()

        # Check pending slot and question
        assert edu["pending_slot"]["slot_type"] == "budget"
        assert edu["pending_slot"]["field"] == "price_max"
        assert "budget" in edu["pending_question"]["text"].lower()
        assert edu["consultation_mode"] == "PROACTIVE_PRODUCT_EDUCATION"
        assert len(edu["suggested_chips"]) > 0

    def test_proactive_product_education_advisor_shoes(self):
        """Universal capability verified on running shoes using live taxonomy/catalog data."""
        edu = ProactiveProductEducationAdvisor.advise(
            product="Running Shoes",
            use_case="marathon training",
            items=[],
        )
        speech = edu["speech_response"]
        assert "marathon training" in speech
        assert "Running Shoes" in speech
        assert "budget" in speech.lower()
        assert edu["pending_slot"]["slot_type"] == "budget"
        assert edu["consultation_mode"] == "PROACTIVE_PRODUCT_EDUCATION"

    def test_proactive_product_education_advisor_college_bag(self):
        """Universal capability verified on college bag using dynamically discovered aspects."""
        sample_aspects = [
            {"localizedAspectName": "Laptop Compartment", "name": "Laptop Compartment"},
            {"localizedAspectName": "Material", "name": "Material"},
            {"localizedAspectName": "Features", "name": "Features"},
            {"localizedAspectName": "Capacity", "name": "Capacity"},
            {"localizedAspectName": "Color", "name": "Color"},
            {"localizedAspectName": "Brand", "name": "Brand"},
        ]
        edu = ProactiveProductEducationAdvisor.advise(
            product="College Bag",
            use_case="university studies",
            items=[],
            category_id="260988",
            taxonomy_aspects=sample_aspects,
        )
        speech = edu["speech_response"]
        assert "College Bag" in speech
        assert "Laptop Compartment" in speech
        assert "Material" in speech
        assert "Features" in speech
        assert "Capacity" in speech
        assert "budget" in speech.lower()
        assert edu["pending_slot"]["slot_type"] == "budget"
        assert edu["consultation_mode"] == "PROACTIVE_PRODUCT_EDUCATION"

    def test_proactive_product_education_advisor_phones(self):
        """Universal capability verified on smartphones using live taxonomy/catalog data."""
        edu = ProactiveProductEducationAdvisor.advise(
            product="iPhone",
            use_case="content creation and social media",
            items=[],
        )
        speech = edu["speech_response"]
        assert "iPhone" in speech
        assert "content creation and social media" in speech
        assert "budget" in speech.lower()
        assert edu["pending_slot"]["slot_type"] == "budget"

    def test_conversational_advisor_triggers_education_when_use_case_known(self):
        """ConversationalAdvisor must automatically enter PROACTIVE_PRODUCT_EDUCATION mode when use_case is set and budget is missing."""
        constraints = {
            "use_case": "university work",
            "search_query": "HP EliteBook",
            "recommendation_allowed": False,
        }
        res = ConversationalAdvisor.build_turn_consultation(
            raw_query="I need it for my university work.",
            clean_product_query="HP EliteBook",
            constraints=constraints,
            discovery_report=None,
            resolved_filters=None,
            items=[{"title": "HP EliteBook 840 G6 i5 16GB 512GB", "price": 320.0}],
        )
        assert res["consultation_mode"] == "PROACTIVE_PRODUCT_EDUCATION"
        assert "HP EliteBook" in res["speech_response"]
        assert "budget" in res["speech_response"].lower()
        assert res["pending_slot"]["slot_type"] == "budget"

    def test_dynamic_attribute_relevance_for_university_laptop(self):
        """AttributeRelevanceEngine must dynamically score CPU, RAM, SSD, Display, Battery as highly relevant for university workload."""
        cat = "PC Laptops & Netbooks"
        prod = "HP EliteBook"
        use = "university work"

        rel_ram = AttributeRelevanceEngine.calculate_relevance(
            attribute_key="ram", product=prod, category_name=cat, use_case=use
        )
        assert rel_ram >= 0.65

        rel_cpu = AttributeRelevanceEngine.calculate_relevance(
            attribute_key="processor", product=prod, category_name=cat, use_case=use
        )
        assert rel_cpu >= 0.70

        rel_ssd = AttributeRelevanceEngine.calculate_relevance(
            attribute_key="ssd", product=prod, category_name=cat, use_case=use
        )
        assert rel_ssd >= 0.70

        rel_display = AttributeRelevanceEngine.calculate_relevance(
            attribute_key="display", product=prod, category_name=cat, use_case=use
        )
        assert rel_display >= 0.70

        rel_battery = AttributeRelevanceEngine.calculate_relevance(
            attribute_key="battery", product=prod, category_name=cat, use_case=use
        )
        assert rel_battery >= 0.35

    @pytest.mark.asyncio
    @pytest.mark.asyncio
    async def test_end_to_end_multiturn_hp_elitebook_journey(self):
        """
        Verify the 3-turn journey end-to-end:
        Turn 1: 'I need HP EliteBook Laptop' -> creates task, asks intended use.
        Turn 2: 'I need it for my university work.' -> preserves task, educates on specs, asks budget.
        Turn 3: 'My budget is around $600' -> preserves task & workload, applies budget ceiling.
        """
        from artemis.gateway.pipeline import execute_full_pipeline
        from artemis.ebay.client import ebay_client
        import uuid

        sample_res = {
            "total": 3,
            "items": [
                {
                    "itemId": "v1|111111111111|0",
                    "title": "HP EliteBook 840 G5 14\" i5-8350U 16GB RAM 256GB SSD",
                    "price": {"value": "249.99", "currency": "USD"},
                    "condition": "Very Good - Refurbished",
                    "conditionId": "2500",
                    "categories": [{"categoryId": "177", "categoryName": "PC Laptops & Netbooks"}],
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "itemId": "v1|222222222222|0",
                    "title": "HP EliteBook 840 G6 14\" i7-8665U 16GB RAM 512GB SSD",
                    "price": {"value": "349.99", "currency": "USD"},
                    "condition": "Very Good - Refurbished",
                    "conditionId": "2500",
                    "categories": [{"categoryId": "177", "categoryName": "PC Laptops & Netbooks"}],
                    "buyingOptions": ["FIXED_PRICE"],
                },
                {
                    "itemId": "v1|333333333333|0",
                    "title": "HP EliteBook 845 G8 14\" Ryzen 7 32GB RAM 512GB SSD",
                    "price": {"value": "549.99", "currency": "USD"},
                    "condition": "Open Box",
                    "conditionId": "1500",
                    "categories": [{"categoryId": "177", "categoryName": "PC Laptops & Netbooks"}],
                    "buyingOptions": ["FIXED_PRICE"],
                },
            ],
            "unconfirmed_items": [],
            "rejected_items": [],
            "is_live_api": True,
            "api_error": None,
            "warnings": [],
            "params": {"q": "HP EliteBook Laptop", "limit": 50, "offset": 0},
        }

        session_id = f"test_e2e_hp_elitebook_{uuid.uuid4().hex[:8]}"

        with patch.object(ebay_client, "search", new_callable=AsyncMock) as mock_search:
            mock_search.return_value = sample_res

            # Turn 1
            t1 = await execute_full_pipeline("I need HP EliteBook Laptop", session_id=session_id)
            assert "error" not in (t1.get("speech_response") or "").lower()
            assert (
                t1.get("constraints", {}).get("pending_slot", {}).get("field") == "use_case"
                or t1.get("consultation_mode") in {"PURPOSE_DISCOVERY", "ASPECT_DISCOVERY", "CATEGORY_INTERVIEW"}
            )

            # Turn 2
            t2 = await execute_full_pipeline("I need it for my university work.", session_id=session_id)
            speech2 = t2.get("speech_response") or ""
            assert "Your search changed while this request was running" not in speech2
            assert "Please restate the product" not in speech2
            assert "HP EliteBook" in speech2
            assert "university work" in speech2
            assert "budget" in speech2.lower()
            assert t2.get("consultation_mode") == "PROACTIVE_PRODUCT_EDUCATION"
            assert t2.get("constraints", {}).get("use_case") == "university work"
            assert t2.get("constraints", {}).get("pending_slot", {}).get("field") == "price_max"

            # Turn 3
            t3 = await execute_full_pipeline("My budget is around $600", session_id=session_id)
            speech3 = t3.get("speech_response") or ""
            assert "Your search changed while this request was running" not in speech3
            assert t3.get("constraints", {}).get("price_max") == 600.0
            assert t3.get("constraints", {}).get("use_case") == "university work"
            assert len(t3.get("items") or []) > 0
