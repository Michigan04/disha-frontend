import asyncio

import pytest

from app.services.chat_graph import ChatGraphError, _chat_messages, build_chat_graph, classify_intent
from app.services.mcp_client import MCPContext, MCPToolError


def answer(**overrides):
    return {
        "answer": "Your current CGPA is in your academic record.",
        "intent": "cgpa",
        "key_points": [],
        "actions": [
            {"label": "Open progress", "route": "/progress"},
            {"label": "External site", "route": "https://example.com"},
        ],
        "follow_up_questions": [],
        "sources": [{"title": "Academic record"}],
        "confidence": "high",
        "escalate_to_human": False,
        **overrides,
    }


def test_graph_retrieves_mcp_context_and_removes_external_routes():
    seen = {}

    def generate(state):
        seen.update(state)
        return {"response": answer()}

    async def context_loader(intent):
        seen["retrieved_intent"] = intent
        return MCPContext(
            {"student": {"cgpa": 7.5}},
            ("get_program_rules", "get_my_academic_summary"),
        )

    result = asyncio.run(build_chat_graph(generate).ainvoke({
        "question": "What is my CGPA?",
        "history": [{"role": "user", "content": "Hello"}],
    }, config={"configurable": {"mcp_context_loader": context_loader}}))

    assert seen["intent"] == "cgpa"
    assert seen["retrieved_intent"] == "cgpa"
    assert seen["context"]["student"]["cgpa"] == 7.5
    assert seen["mcp_tools"] == ["get_program_rules", "get_my_academic_summary"]
    assert result["response"]["intent"] == "cgpa"
    assert result["response"]["actions"] == [{"label": "Open progress", "route": "/progress"}]


def test_academic_policy_query_retrieves_and_cites_document_metadata():
    question = (
        "According to the September 2026 Grading Document, what are the assessment "
        "components and grading rules applicable to my courses?"
    )
    document = {
        "title": "September Grading Document",
        "academic_term": "September 2026",
        "document_type": "grading_policy",
        "version": 2,
        "page_start": 3,
        "page_end": 4,
        "content": "Assessment components and grading rules.",
    }
    seen = {}

    def generate(state):
        seen["context"] = state["context"]
        return {"response": answer(intent=state["intent"])}

    async def context_loader(intent):
        seen["retrieved_intent"] = intent
        return MCPContext(
            {
                "student": {"courses": [{"name": "Statistics II"}]},
                "academic_knowledge": {
                    "resolved_term": "September 2026",
                    "grading_policy_available": True,
                    "documents": [document],
                },
            },
            (
                "get_program_rules",
                "get_my_academic_summary",
                "search_academic_knowledge",
            ),
        )

    result = asyncio.run(build_chat_graph(generate).ainvoke(
        {"question": question, "history": []},
        config={"configurable": {"mcp_context_loader": context_loader}},
    ))

    assert result["intent"] == "academic"
    assert seen["retrieved_intent"] == "academic"
    assert seen["context"]["academic_knowledge"]["documents"] == [document]
    assert result["mcp_tools"][-1] == "search_academic_knowledge"
    assert result["response"]["intent"] == "academic"
    assert result["response"]["sources"] == [
        {
            "title": "September Grading Document",
            "academic_term": "September 2026",
            "version": 2,
            "page_start": 3,
            "page_end": 4,
        },
        {"title": "Your academic record"},
    ]


def test_academic_policy_without_retrieved_chunks_does_not_invent_an_answer():
    async def context_loader(_intent):
        return MCPContext(
            {
                "academic_knowledge": {
                    "resolved_term": "September 2026",
                    "grading_policy_available": False,
                    "documents": [],
                },
            },
            ("get_program_rules", "get_my_academic_summary", "search_academic_knowledge"),
        )

    result = asyncio.run(build_chat_graph(
        lambda _state: {"response": answer(answer="The final exam is worth 40%.", intent="academic")}
    ).ainvoke(
        {"question": "What are the assessment rules for September 2026?", "history": []},
        config={"configurable": {"mcp_context_loader": context_loader}},
    ))

    assert "No active grading document was returned for September 2026." in result["response"]["answer"]
    assert "40%" not in result["response"]["answer"]
    assert result["response"]["sources"] == []
    assert result["response"]["confidence"] == "low"


def test_unresolved_term_is_reported_instead_of_using_global_active_term():
    async def context_loader(_intent):
        return MCPContext(
            {
                "academic_knowledge": {
                    "resolved_term": None,
                    "grading_policy_available": None,
                    "documents": [],
                },
            },
            ("get_program_rules", "get_my_academic_summary", "search_academic_knowledge"),
        )

    result = asyncio.run(build_chat_graph(
        lambda _state: {"response": answer(intent="academic")}
    ).ainvoke(
        {"question": "What are the assessment weightages for my courses?", "history": []},
        config={"configurable": {"mcp_context_loader": context_loader}},
    ))

    assert "current academic term could not be established" in result["response"]["answer"]
    assert "September 2026" not in result["response"]["answer"]
    assert result["response"]["confidence"] == "low"


def test_prediction_breakdown_keeps_policy_and_prediction_provenance_distinct():
    question = "What is my predicted final score calculation?"
    document = {
        "title": "September Grading Document",
        "document_type": "grading_policy",
        "academic_term": "September 2026",
        "version": 2,
        "page_start": 9,
        "page_end": 10,
        "content": "Policy uses a max of two weighted assessment formulas.",
    }
    prediction = {
        "scheme_source": "CourseContent",
        "scheme": {
            "parts": [
                {"key": "assignments", "weight": 10},
                {"key": "quiz1", "weight": 20},
                {"key": "quiz2", "weight": 20},
                {"key": "endterm", "weight": 50},
            ],
            "adjust": -2,
        },
        "components": [
            {
                "key": "quiz2",
                "weight_percent": 20,
                "recorded_score": None,
                "used_score": 67.9,
                "status": "estimated",
                "weighted_contribution": 13.58,
            },
        ],
    }
    seen = {}

    def generate(state):
        seen["context"] = state["context"]
        return {
            "response": answer(
                answer="The recorded scores and prediction estimates are distinct from the policy.",
                intent=state["intent"],
            )
        }

    async def context_loader(_intent):
        return MCPContext(
            {
                "student": {
                    "current_term": "September 2026",
                    "courses": [{
                        "name": "Statistics for Data Science II",
                        "recorded_assessments": {"quiz1": 60, "quiz2": None},
                        "prediction_provenance": prediction,
                    }],
                },
                "academic_knowledge": {
                    "resolved_term": "September 2026",
                    "grading_policy_available": True,
                    "documents": [document],
                },
            },
            ("get_my_academic_summary", "search_academic_knowledge"),
        )

    result = asyncio.run(build_chat_graph(generate).ainvoke(
        {"question": question, "history": []},
        config={"configurable": {"mcp_context_loader": context_loader}},
    ))

    assert result["intent"] == "prediction"
    assert seen["context"]["student"]["courses"][0]["recorded_assessments"]["quiz2"] is None
    assert seen["context"]["student"]["courses"][0]["prediction_provenance"] == prediction
    assert result["response"]["sources"] == [
        {
            "title": "September Grading Document",
            "academic_term": "September 2026",
            "version": 2,
            "page_start": 9,
            "page_end": 10,
        },
        {"title": "Your academic record"},
    ]


def test_chat_prompt_distinguishes_recorded_marks_estimates_and_policy():
    prompt = _chat_messages({
        "question": "Explain the prediction weights and policy.",
        "context": {
            "student": {"courses": []},
            "academic_knowledge": {"resolved_term": "September 2026"},
        },
    })[0]["content"]

    assert "label recorded marks as recorded, estimated inputs as estimates" in prompt
    assert "not necessarily official policy" in prompt
    assert "compare the two sources explicitly" in prompt
    assert "never substitute the globally active term" in prompt


def test_risk_answer_uses_recorded_reasons_without_inventing_assessment_timing():
    seen = {}

    def generate(state):
        seen["intent"] = state["intent"]
        return {
            "response": answer(
                answer="Programming in Python is closer to its final assessment.",
                intent=state["intent"],
            )
        }

    async def context_loader(intent):
        seen["retrieved_intent"] = intent
        return MCPContext(
            {
                "risk": {
                    "level": "high",
                    "reasons": [{"key": "failed_attempt", "text": "One course has a failed attempt."}],
                },
                "program_rules": {"version": "current"},
            },
            ("get_program_rules", "get_my_academic_summary"),
        )

    result = asyncio.run(build_chat_graph(generate).ainvoke(
        {"question": "Why is my academic risk high?", "history": []},
        config={"configurable": {"mcp_context_loader": context_loader}},
    ))

    assert seen == {"intent": "risk", "retrieved_intent": "risk"}
    assert result["response"]["intent"] == "risk"
    assert "One course has a failed attempt." in result["response"]["answer"]
    assert "closer to its final assessment" not in result["response"]["answer"]


def test_live_session_question_routes_to_upcoming_meetings_tool():
    seen = {}

    def generate(state):
        seen.update(state)
        return {"response": answer(intent=state["intent"])}

    async def context_loader(intent):
        seen["retrieved_intent"] = intent
        return MCPContext(
            {"meetings": [{"title": "Upcoming class"}]},
            (
                "get_program_rules",
                "get_my_academic_summary",
                "get_my_upcoming_meetings",
            ),
        )

    result = asyncio.run(build_chat_graph(generate).ainvoke({
        "question": "When is my next live session?",
        "history": [],
    }, config={"configurable": {"mcp_context_loader": context_loader}}))

    assert result["intent"] == "meetings"
    assert seen["retrieved_intent"] == "meetings"
    assert seen["mcp_tools"][-1] == "get_my_upcoming_meetings"


def _cgpa_context():
    return {
        "student": {
            "cgpa": 7.83,
            "level": "foundation",
            "cgpa_projection": {
                "completed_credits": 30,
                "completed_weighted_grade_points": 234.9,
                "remaining_courses": [
                    {"id": "stats2", "name": "Statistics II", "credits": 4, "predicted_grade": "C"},
                    {"id": "python", "name": "Programming in Python", "credits": 4, "predicted_grade": "C"},
                ],
            },
        },
        "program_rules": {
            "grade_points": {"S": 10, "A": 9, "B": 8, "C": 7, "D": 6, "E": 4, "U": 0},
            "levels": {"foundation": {"label": "Foundation"}},
        },
    }


def test_target_grade_answer_uses_credit_weighted_calculation_and_conversation_target():
    def generate(_state):
        return {"response": answer(answer="Aim for high grades.", key_points=["Maybe A or S."])}

    async def context_loader(_intent):
        return MCPContext(_cgpa_context(), ("get_program_rules", "get_my_academic_summary"))

    result = asyncio.run(build_chat_graph(generate).ainvoke({
        "question": "So should the target be A or S? Is it possible to achieve that?",
        "history": [
            {"role": "user", "content": "How to achieve 8 CGPA by the end of foundation?"},
            {"role": "user", "content": "If I get B in both, what will it be?"},
            {"role": "user", "content": "Then how did you say B would reach 8?"},
            {"role": "user", "content": "No, that average is incorrect."},
            {"role": "user", "content": "Should the target be A or S?"},
            {"role": "user", "content": "What grades do you expect in my remaining courses?"},
            {"role": "user", "content": "What grade do I need to reach it?"},
        ],
    }, config={"configurable": {"mcp_context_loader": context_loader}}))

    response = result["response"]
    assert "at least A in each remaining course" in response["answer"]
    assert "8.08" in response["answer"]
    assert "B in all remaining courses gives 7.87" in response["key_points"][1]


def test_hypothetical_grade_answer_is_overridden_with_exact_projection():
    def generate(_state):
        return {"response": answer(answer="B will give you 8.00.")}

    async def context_loader(_intent):
        return MCPContext(_cgpa_context(), ("get_program_rules", "get_my_academic_summary"))

    result = asyncio.run(build_chat_graph(generate).ainvoke({
        "question": "If I get B in both, what will my CGPA be?",
        "history": [{"role": "user", "content": "How to achieve 8 CGPA by the end of foundation?"}],
    }, config={"configurable": {"mcp_context_loader": context_loader}}))

    response = result["response"]
    assert "will be 7.87" in response["answer"]
    assert "below your target of 8.00" in response["answer"]


def test_target_answer_says_when_even_the_top_grade_is_not_enough():
    context = _cgpa_context()
    context["student"]["cgpa_projection"].update({
        "completed_credits": 90,
        "completed_weighted_grade_points": 630,
    })

    def generate(_state):
        return {"response": answer(answer="You can probably reach 8.00.")}

    async def context_loader(_intent):
        return MCPContext(context, ("get_program_rules", "get_my_academic_summary"))

    result = asyncio.run(build_chat_graph(generate).ainvoke({
        "question": "Can I reach 8 CGPA by the end of foundation?",
        "history": [],
    }, config={"configurable": {"mcp_context_loader": context_loader}}))

    response = result["response"]
    assert "not reachable" in response["answer"]
    assert "even S in every remaining course would give you 7.24" in response["answer"]


def test_target_analysis_includes_prediction_and_minimum_mixed_grade_combinations():
    context = _cgpa_context()
    context["student"]["courses"] = [
        {
            "id": "stats2",
            "name": "Statistics II",
            "credits": 6,
            "state": "in_progress",
            "grade": None,
            "is_current_term": True,
            "predicted_score": 68.0,
            "predicted_grade": "C",
        },
        {
            "id": "python",
            "name": "Programming in Python",
            "credits": 2,
            "state": "in_progress",
            "grade": None,
            "is_current_term": True,
            "predicted_score": 67.0,
            "predicted_grade": "C",
        },
    ]
    context["student"]["cgpa_projection"]["remaining_courses"] = [
        {"id": "stats2", "name": "Statistics II", "credits": 6, "predicted_grade": "C"},
        {"id": "python", "name": "Programming in Python", "credits": 2, "predicted_grade": "C"},
    ]

    def generate(_state):
        return {
            "response": answer(
                answer="You have passed both courses. Your target should be achievable.",
                confidence="high",
            )
        }

    async def context_loader(_intent):
        return MCPContext(context, ("get_program_rules", "get_my_academic_summary"))

    result = asyncio.run(build_chat_graph(generate).ainvoke({
        "question": (
            "Will I pass both courses, and is there enough data to assess my CGPA target of 8.00?"
        ),
        "history": [],
    }, config={"configurable": {"mcp_context_loader": context_loader}}))

    response = result["response"]
    assert result["intent"] == "cgpa"
    assert response["intent"] == "cgpa"
    assert "still in progress" in response["answer"]
    assert "not an official result" in response["answer"]
    assert "current predicted grades hold" in response["answer"]
    assert "7.66" in response["answer"]
    assert "A in every remaining course" in response["answer"]
    assert "8.08" in response["answer"]
    assert "Statistics II: A, Programming in Python: B (projected CGPA 8.02)" in response["answer"]
    assert "Statistics II: B, Programming in Python: A (projected CGPA 7.92)" in response["answer"]
    assert "Statistics II: A, Programming in Python: B" in response["answer"]
    assert "8.02" in response["answer"]
    assert "officially passed" not in response["answer"]
    assert response["confidence"] == "medium"


def test_prediction_answer_does_not_claim_in_progress_courses_are_passed():
    context = _cgpa_context()
    context["student"]["courses"] = [
        {
            "id": "stats2",
            "name": "Statistics II",
            "state": "in_progress",
            "is_current_term": True,
            "predicted_score": 68.0,
            "predicted_grade": "C",
        },
        {
            "id": "python",
            "name": "Programming in Python",
            "state": "in_progress",
            "is_current_term": True,
            "predicted_score": 67.0,
            "predicted_grade": "C",
        },
    ]

    def generate(_state):
        return {"response": answer(answer="You have passed every current course.")}

    async def context_loader(_intent):
        return MCPContext(context, ("get_program_rules", "get_my_academic_summary"))

    result = asyncio.run(build_chat_graph(generate).ainvoke({
        "question": "Will I pass my courses this term?",
        "history": [],
    }, config={"configurable": {"mcp_context_loader": context_loader}}))

    response = result["response"]
    assert response["intent"] == "prediction"
    assert "Statistics II is still in progress" in response["answer"]
    assert "Programming in Python is still in progress" in response["answer"]
    assert "predicted grade C" in response["answer"]
    assert "not an official result" in response["answer"]
    assert "passed every current course" not in response["answer"]


def test_support_question_uses_support_intent_and_personalizes_services():
    context = _cgpa_context()
    context["risk"] = {"level": "low"}
    context["student"]["courses"] = [
        {
            "id": "python",
            "name": "Programming in Python",
            "state": "not_cleared",
            "failed_attempts": 1,
            "study_plan_available": True,
            "guide_available": True,
        },
    ]
    context["student"]["support_plan"] = None
    context["program_rules"]["risk_levels"] = {
        "low": {"support": "Guidance from past students"},
        "high": {"support": "Instructor support"},
        "none": {"support": ""},
    }
    seen = {}

    def generate(state):
        seen["intent"] = state["intent"]
        return {"response": answer(answer="You need A grades.", intent="cgpa")}

    async def context_loader(intent):
        seen["retrieved_intent"] = intent
        return MCPContext(context, ("get_program_rules", "get_my_academic_summary"))

    result = asyncio.run(build_chat_graph(generate).ainvoke({
        "question": "What support services are available to help me achieve my target CGPA?",
        "history": [{"role": "user", "content": "How to achieve 8 CGPA by the end of foundation?"}],
    }, config={"configurable": {"mcp_context_loader": context_loader}}))

    response = result["response"]
    assert seen == {"intent": "support", "retrieved_intent": "support"}
    assert response["intent"] == "support"
    assert "at least A in each remaining course" in response["answer"]
    assert "guidance from past students" in response["answer"]
    assert any("study plan" in point.lower() for point in response["key_points"])
    assert response["actions"] == [{
        "label": "Open Programming in Python study plan",
        "route": "/courses/python?tab=plan",
    }]


def test_graph_rejects_malformed_structured_reply():
    graph = build_chat_graph(lambda _: {"response": {"answer": "Missing required fields"}})

    async def context_loader(_intent):
        return MCPContext({}, ("get_program_rules",))

    result = asyncio.run(graph.ainvoke(
        {"question": "Will I pass?"},
        config={"configurable": {"mcp_context_loader": context_loader}},
    ))

    assert result["generation_attempts"] == 2
    assert result["model_name"] == "Disha validated fallback"
    assert result["response"]["confidence"] == "low"
    assert result["response"]["escalate_to_human"] is True


def test_graph_retries_once_then_validates_the_second_reply():
    attempts = 0

    def generate(_state):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return {"response": {"answer": "Malformed"}}
        return {"response": answer()}

    async def context_loader(_intent):
        return MCPContext({}, ("get_program_rules",))

    result = asyncio.run(build_chat_graph(generate).ainvoke(
        {"question": "What is my CGPA?"},
        config={"configurable": {"mcp_context_loader": context_loader}},
    ))

    assert attempts == 2
    assert result["generation_attempts"] == 2
    assert result["response"]["answer"] == answer()["answer"]


def test_graph_uses_validated_fallback_after_second_generation_failure():
    attempts = 0

    def generate(_state):
        nonlocal attempts
        attempts += 1
        raise ChatGraphError("Model returned invalid JSON.")

    async def context_loader(_intent):
        return MCPContext({"student": {"cgpa": 7.25}}, ("get_my_academic_summary",))

    result = asyncio.run(build_chat_graph(generate).ainvoke(
        {"question": "What is my CGPA?"},
        config={"configurable": {"mcp_context_loader": context_loader}},
    ))

    assert attempts == 2
    assert result["model_provider"] == "rules"
    assert result["model_name"] == "Disha validated fallback"
    assert result["response"]["confidence"] == "low"
    assert result["response"]["escalate_to_human"] is True
    assert "7.25" in result["response"]["key_points"][0]


def test_registration_follow_up_keeps_context_without_claiming_validation():
    graph = build_chat_graph(lambda _state: {"response": answer(intent="registration")})

    async def context_loader(_intent):
        return MCPContext({}, ("get_program_rules",))

    result = asyncio.run(graph.ainvoke({
        "question": "Term 4, Statistics II",
        "history": [{"role": "user", "content": "Can I register for the next term?"}],
    }, config={"configurable": {"mcp_context_loader": context_loader}}))

    assert result["intent"] == "registration"
    assert "cannot currently verify" in result["response"]["answer"]
    assert result["response"]["escalate_to_human"] is False


def test_registration_request_asks_for_missing_term_and_courses_without_model():
    def unexpected_generate(_state):
        pytest.fail("A registration clarification should not call the model.")

    result = asyncio.run(build_chat_graph(unexpected_generate).ainvoke({
        "question": "Can I register for the next term?",
        "history": [],
    }))

    assert result["intent"] == "registration"
    assert result["model_name"] == "Disha registration clarification"
    assert "Which term and which course" in result["response"]["answer"]
    assert result["mcp_tools"] == []


def test_graph_requires_mcp_context_loader():
    graph = build_chat_graph(lambda _: {"response": answer()})

    with pytest.raises(ChatGraphError, match="not configured"):
        asyncio.run(graph.ainvoke({"question": "Will I pass?"}))


def test_graph_propagates_mcp_service_errors():
    graph = build_chat_graph(lambda _: {"response": answer()})

    async def unavailable(_intent):
        raise MCPToolError("MCP is unavailable.")

    with pytest.raises(MCPToolError, match="MCP is unavailable"):
        asyncio.run(graph.ainvoke(
            {"question": "Will I pass?"},
            config={"configurable": {"mcp_context_loader": unavailable}},
        ))


def test_scope_guardrail_refuses_quiz_solutions_and_standalone_arithmetic_without_mcp_or_model():
    def unexpected_generate(_state):
        pytest.fail("Out-of-scope requests must not reach a model.")

    graph = build_chat_graph(unexpected_generate)
    result = asyncio.run(graph.ainvoke({"question": "Can you solve this quiz for me?"}))

    assert result["intent"] == "out_of_scope"
    assert "can't solve quizzes" in result["response"]["answer"]
    assert result["model_provider"] == "rules"
    assert result["mcp_tools"] == []

    assert classify_intent("What is 23 * 4?") == "out_of_scope"
    assert classify_intent("What is my CGPA?") == "cgpa"
    assert classify_intent(
        "According to the September 2026 Grading Document, what are the assessment components and grading rules applicable to my courses?"
    ) == "academic"
    assert classify_intent(
        "What does the Student Handbook say about academic integrity?"
    ) == "academic"
    assert classify_intent("What are the weightages for my courses?") == "academic"
    assert classify_intent("What does this academic document say about my courses?") == "academic"
    assert classify_intent("Why is my academic risk high?") == "risk"
    assert classify_intent("I feel overwhelmed", {"distress_detected": True}) == "support"


def test_distress_support_answer_mentions_in_app_check_in_and_no_shared_chat_text():
    graph = build_chat_graph(lambda state: {"response": answer(intent=state["intent"])})

    async def context_loader(_intent):
        return MCPContext(
            {
                "student": {"courses": [], "support_plan": None},
                "risk": {"level": "none"},
                "program_rules": {"risk_levels": {"none": {"support": ""}}},
            },
            ("get_program_rules", "get_my_academic_summary"),
        )

    result = asyncio.run(graph.ainvoke({
        "question": "I feel overwhelmed",
        "support_signal": {
            "distress_detected": True,
            "distress_escalated": True,
        },
    }, config={"configurable": {"mcp_context_loader": context_loader}}))

    assert result["intent"] == "support"
    assert "notified your support team" in result["response"]["answer"]
    assert any("message text is not included" in point for point in result["response"]["key_points"])


def test_distress_cue_is_acknowledged_even_when_the_question_is_about_cgpa():
    graph = build_chat_graph(lambda _state: {"response": answer()})

    async def context_loader(_intent):
        return MCPContext({}, ("get_program_rules", "get_my_academic_summary"))

    result = asyncio.run(graph.ainvoke({
        "question": "I'm overwhelmed. What is my CGPA?",
        "support_signal": {"distress_detected": True},
    }, config={"configurable": {"mcp_context_loader": context_loader}}))

    assert result["intent"] == "cgpa"
    assert "feels stressful" in result["response"]["answer"]
    assert any("message text is not included" in point for point in result["response"]["key_points"])

def test_hybrid_personal_assessment_question_routes_to_prediction():
    question = (
        "For Statistics for Data Science II, show my recorded assessment scores "
        "and explain how they contribute to my current predicted final score. "
        "List the exact marks and weightages used for each component."
    )

    assert classify_intent(question) == "prediction"
    assert classify_intent("What are the weightages for my courses?") == "academic"


def test_named_course_assessment_breakdown_uses_snapshot_values():
    question = (
        "For Statistics for Data Science II, show my recorded assessment scores "
        "and explain how they contribute to my current predicted final score. "
        "List the exact marks and weightages used for each component."
    )

    prediction = {
        "scheme_source": "CourseContent",
        "scheme": {
            "parts": [
                {"key": "assignments", "weight": 10},
                {"key": "quiz1", "weight": 20},
                {"key": "quiz2", "weight": 20},
                {"key": "endterm", "weight": 50},
            ],
            "adjust": -2,
        },
        "components": [
            {
                "key": "assignments",
                "weight_percent": 10,
                "recorded_score": 77.5,
                "used_score": 78,
                "status": "recorded",
                "weighted_contribution": 7.8,
            },
            {
                "key": "quiz1",
                "weight_percent": 20,
                "recorded_score": 60,
                "used_score": 60,
                "status": "recorded",
                "weighted_contribution": 12,
            },
            {
                "key": "quiz2",
                "weight_percent": 20,
                "recorded_score": None,
                "used_score": 67.9,
                "status": "estimated",
                "weighted_contribution": 13.58,
            },
            {
                "key": "endterm",
                "weight_percent": 50,
                "recorded_score": None,
                "used_score": 67.9,
                "status": "estimated",
                "weighted_contribution": 33.95,
            },
        ],
    }

    document = {
        "title": "September Grading Document",
        "document_type": "grading_policy",
        "academic_term": "September 2026",
        "version": 2,
        "page_start": 9,
        "page_end": 10,
        "content": "Policy uses a max of two weighted assessment formulas.",
    }

    async def context_loader(_intent):
        return MCPContext(
            {
                "student": {
                    "current_term": "September 2026",
                    "courses": [{
                        "name": "Statistics for Data Science II",
                        "predicted_score": 67.3,
                        "predicted_grade": "C",
                        "recorded_assessments": {
                            "term": "September 2026",
                            "assignment_average": 77.5,
                            "assignment_count": 2,
                            "quiz1": 60,
                            "quiz2": None,
                            "endterm": None,
                            "other_scores": {"oppe1": 65},
                        },
                        "prediction_provenance": prediction,
                    }],
                },
                "academic_knowledge": {
                    "resolved_term": "September 2026",
                    "grading_policy_available": True,
                    "documents": [document],
                },
            },
            ("get_my_academic_summary", "search_academic_knowledge"),
        )

    result = asyncio.run(build_chat_graph(
        lambda state: {
            "response": answer(intent=state["intent"])
        }
    ).ainvoke(
        {"question": question, "history": []},
        config={"configurable": {"mcp_context_loader": context_loader}},
    ))

    response = result["response"]
    text = response["answer"]

    assert result["intent"] == "prediction"
    assert "Assignment average: 77.5" in text
    assert "Quiz 1: 60" in text
    assert "Quiz 2: unavailable" in text
    assert "oppe1: 65" in text
    assert "weight 20%" in text
    assert "weighted contribution 13.58" in text
    assert "status estimated" in text
    assert "predicted final score: 67.3" in text
    assert "CourseContent" in text
    assert response["escalate_to_human"] is False


@pytest.mark.parametrize("question", [
    "How is the final course score calculated for Statistics II?",
    "How is the final score calculated in Statistics II?",
    "What is the formula for the course grade in Python?",
    "How are marks computed for Maths 1?",
])
def test_score_calculation_questions_search_grading_documents(question):
    assert classify_intent(question) == "academic"


def test_my_predicted_final_score_breakdown_is_still_a_prediction():
    assert classify_intent("How is my predicted final score calculated from my marks?") == "prediction"
