"""Phase 2E: owner answers feed FAQs through answer_key; AI drafts stay consistent with them. Tests run on wa_test only."""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models.onboarding import OnboardingItem
from app.services.onboarding import generate
from app.services.playbooks import PLAYBOOKS, faq_topic_names, get as get_playbook
from tests.conftest import db_session
from tests.test_phase2b_onboarding import _drive, _new_run
from tests.test_phase2c_part1 import _fake_ai, _items
from tests.test_plans_admin import set_plan


async def _run_with_answers(ws, monkeypatch, industry: str, answers: dict, ai_reply: dict | None = None) -> tuple[str, list[dict]]:
    """Creates and drives a run. Returns (run id, the prompts sent to the AI)."""
    calls: list[dict] = []
    _fake_ai(monkeypatch, ai_reply or {"faq": {}}, calls)
    await set_plan(ws, "pro")
    run_id = await _new_run(ws, consent=False, website_url=None, answers=answers, upload=None, industry=industry)
    await _drive(ws, run_id)
    return run_id, calls


def test_every_playbook_maps_its_faq_topics_to_valid_owner_keys():
    """Every playbook has 4 FAQ topics. An answer_key, when present, is one of the owner's five answer fields, and no key is used twice."""
    valid = set(generate.ANSWER_KEYS)
    assert set(PLAYBOOKS) == {"salon_spa", "gym_fitness", "clinic", "real_estate", "coaching_education",
                              "restaurant_cloud_kitchen", "d2c_retail", "other"}
    for industry, pb in PLAYBOOKS.items():
        rows = pb["faq_topics"]
        assert len(rows) == 4, industry
        assert all(isinstance(r.get("topic"), str) and r["topic"] for r in rows), industry
        keys = [r["answer_key"] for r in rows if "answer_key" in r]
        assert set(keys) <= valid, (industry, keys)
        assert len(keys) == len(set(keys)), f"{industry}: an owner answer may feed only one FAQ"


async def test_mapped_owner_answer_becomes_a_ready_faq_with_the_owners_text(wsa, monkeypatch):
    """Clinic maps 'doctors and departments' to the owner's services answer. That FAQ must be ready and use the owner's text,
    and the AI must not be asked to write it."""
    owner_text = "Dr. Mehta (cardiology) and Dr. Rao (dental). Walk-ins welcome on weekdays."
    run_id, calls = await _run_with_answers(wsa, monkeypatch, "clinic", {"services": owner_text})
    faqs = {i.payload["topic"]: i for i in await _items(run_id, "faq")}
    doctors = faqs["doctors and departments"]
    assert doctors.status == "ready"
    assert doctors.payload["answer"] == owner_text
    assert doctors.why == "From your answer."
    # The AI call (if any) covers only the topics the owner did not answer.
    prompt = calls[0]["messages"][0]["content"]
    assert "for these topics: ['fees and payment', 'timings', 'preparation and rescheduling']" in prompt
    assert "doctors and departments" not in prompt


async def test_unmapped_topic_is_drafted_by_ai_with_masked_owner_answers_in_the_prompt(wsa, monkeypatch):
    """'preparation and rescheduling' has no owner key, so the AI drafts it as needs_review. The prompt must carry every owner
    answer, with the phone number and email masked."""
    answers = {
        "services": "Dr. Mehta, call 9811122233 or write to front.desk@clinic.example for bookings.",
        "hours": "Monday to Saturday, 10 AM to 6 PM.",
    }
    run_id, calls = await _run_with_answers(
        wsa, monkeypatch, "clinic", answers,
        ai_reply={"faq": {"preparation and rescheduling": "Please arrive 10 minutes early. Reply to reschedule.",
                          "fees and payment": "Consultation fees are listed on our price sheet."}})
    assert len(calls) == 1, "one FAQ-drafting call for every unmapped topic"
    prompt = calls[0]["messages"][0]["content"]
    assert "Monday to Saturday, 10 AM to 6 PM." in prompt, "owner answers must reach the AI"
    assert "9811122233" not in prompt and "front.desk@clinic.example" not in prompt, "contact details must be masked"
    assert "[number]" in prompt and "[email]" in prompt
    drafted = {i.payload["topic"]: i for i in await _items(run_id, "faq")}
    prep = drafted["preparation and rescheduling"]
    assert prep.status == "needs_review"
    assert prep.payload["answer"] == "Please arrive 10 minutes early. Reply to reschedule."
    assert drafted["fees and payment"].status == "needs_review"


async def test_no_owner_answers_keeps_the_existing_behaviour(wsa, monkeypatch):
    """With no owner answers, every topic is drafted by AI as needs_review, exactly as before this phase."""
    run_id, calls = await _run_with_answers(
        wsa, monkeypatch, "clinic", {},
        ai_reply={"faq": {t: "Yes, we can help with that." for t in faq_topic_names(get_playbook("clinic"))}})
    assert len(calls) == 1
    faqs = await _items(run_id, "faq")
    assert len(faqs) == 4 and all(f.status == "needs_review" for f in faqs)
    assert not [f for f in faqs if f.status == "ready"]
    assert all(f.payload["answer"] for f in faqs)


# ---- empty-audience campaign: waits for contacts, never fails, never sends -----------------------------------------------------

async def _old_contact(ws, phone: str, days: int) -> None:
    """A contact who can receive messages and was last contacted `days` ago."""
    from datetime import datetime, timedelta, timezone
    from app.models.contact import Contact
    await ws.inbound("Hi, I'd like to know more", from_=phone, name="Asha Rao")
    async with await db_session() as db:
        c = (await db.execute(select(Contact).where(Contact.tenant_id == uuid.UUID(ws.tenant_id), Contact.phone == phone))).scalar_one()
        c.last_contacted_at = datetime.now(timezone.utc) - timedelta(days=days)
        await db.commit()


async def test_empty_audience_campaign_waits_for_contacts_and_never_sends(wsa, meta):
    """Clinic's first campaign targets 'Not seen in 180+ days'. With nobody in it, the campaign waits (no failure, no draft left
    behind, nothing sent). After a contact fits the audience and go-live runs again, it creates one pending approval."""
    from sqlalchemy import func
    from app.models.broadcast import Broadcast
    from tests.test_phase2d import _approve_template, _campaign_item, _golive_all, _new_run_for, _send_approvals
    from tests.test_plans_admin import set_plan

    await set_plan(wsa, "pro")
    run_id = await _new_run_for(wsa, industry="clinic", answers={})
    await _golive_all(wsa, run_id)
    await _approve_template(wsa, "checkup_reminder")  # template approved, audience still empty

    item = await _campaign_item(run_id)
    assert item.status == "waiting", item.status
    assert item.applied_ref == {"waiting_kind": "contacts", "segment_id": item.applied_ref["segment_id"],
                                "segment": "Not seen in 180+ days"}
    assert item.applied_ref["segment_id"], "the waiting campaign must point at its segment"
    async with await db_session() as db:
        assert (await db.execute(select(func.count()).select_from(Broadcast).where(Broadcast.tenant_id == uuid.UUID(wsa.tenant_id)))).scalar_one() == 0
    assert await _send_approvals(wsa) == []

    await _old_contact(wsa, "919811100001", days=200)  # now one contact fits the audience
    await _golive_all(wsa, run_id)  # go-live runs again and picks the waiting campaign up
    item = await _campaign_item(run_id)
    assert item.status == "applied", item.status
    assert len(await _send_approvals(wsa)) == 1, "exactly one pending send approval, never a send"
