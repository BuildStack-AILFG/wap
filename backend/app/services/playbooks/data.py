"""Industry playbooks, as plain data. Nothing here runs by itself: onboarding turns these into draft items, and go-live applies
them through the tools executor.

Rules every playbook follows (tests enforce them):
- Template bodies pass template_autopilot.check_draft and validate_template.
- Automations use only the flow engine's node types (start, send_message, add_tag, end).
- Each FAQ topic may name an owner answer key (services, hours, policy, offers, prices). When the owner answered that
  question, the FAQ is created from the owner's text. A topic without a key, or without an answer, is drafted by AI.
- Segment rules use only fields that segments.py knows. A relative date is written as {"days_ago": N} and resolved on apply.
"""

from __future__ import annotations

PLAYBOOKS: dict[str, dict] = {
    "salon_spa": {
        "title": "Salon & spa",
        "goal": "Book appointments, answer service and price questions, and bring back clients who have not visited in a while.",
        "default_tone": "warm, friendly and personal",
        "questions": [
            "Which services bring in the most clients?",
            "What are your opening hours and do you take walk-ins?",
            "What is your cancellation or no-show policy?",
            "Which offers do you run during festivals?",
        ],
        "faq_topics": [{"topic": "services and prices", "answer_key": "services"}, {"topic": "booking and walk-ins"}, {"topic": "timings", "answer_key": "hours"}, {"topic": "products used"}],
        "templates": [
            {"name": "appointment_confirmation", "category": "UTILITY", "body": "Hi {{1}}, your {{2}} appointment is confirmed for {{3}}. See you soon!",
             "body_examples": ["Priya", "haircut", "Sat 6 PM"], "footer": None},
            {"name": "come_back_offer", "category": "MARKETING", "body": "Hi {{1}}, we miss you! Book a {{2}} this month and get {{3}} off.",
             "body_examples": ["Priya", "facial", "15%"], "footer": "Reply STOP to opt out"},
        ],
        "automations": [{"name": "Welcome and booking link", "trigger": "incoming_message",
                         "texts": ["Hi! Thanks for messaging us. Reply with the service you want and we will help you book."]}],
        "segments": [
            {"name": "New clients (last 30 days)", "match": "all", "rules": [{"field": "created_after", "op": "eq", "value": {"days_ago": 30}}]},
            {"name": "Lapsed 60+ days", "match": "all", "rules": [{"field": "last_contacted_before", "op": "eq", "value": {"days_ago": 60}}]},
        ],
        "first_campaign": {"name": "Comeback offer", "template": "come_back_offer", "segment": "Lapsed 60+ days",
                           "variable_mapping": {"body": {"1": {"source": "name"}, "2": {"source": "fixed", "value": "facial"}, "3": {"source": "fixed", "value": "15%"}}}},
    },
    "gym_fitness": {
        "title": "Gym & fitness",
        "goal": "Answer membership and class questions, book trial sessions, and win back members whose plans have lapsed.",
        "default_tone": "energetic, encouraging and clear",
        "questions": [
            "What membership plans do you sell and what do they cost?",
            "Do you offer free trial classes?",
            "What are the class timings and trainers?",
            "What is your freeze or refund policy?",
        ],
        "faq_topics": [{"topic": "membership plans and prices", "answer_key": "prices"}, {"topic": "trial passes", "answer_key": "offers"}, {"topic": "class timetable", "answer_key": "hours"}, {"topic": "freeze and refund rules", "answer_key": "policy"}],
        "templates": [
            {"name": "trial_booked", "category": "UTILITY", "body": "Hi {{1}}, your free trial class is booked for {{2}}. Bring water and a towel!",
             "body_examples": ["Rahul", "Mon 7 AM"], "footer": None},
            {"name": "membership_offer", "category": "MARKETING", "body": "Hi {{1}}, join {{2}} this week and pay {{3}} less on your first month.",
             "body_examples": ["Rahul", "annual plan", "20%"], "footer": "Reply STOP to opt out"},
        ],
        "automations": [{"name": "Trial pass request", "trigger": "incoming_message",
                         "texts": ["Welcome! Reply TRIAL to book a free class, or tell us your goal and we will suggest a plan."]}],
        "segments": [
            {"name": "New enquiries (last 14 days)", "match": "all", "rules": [{"field": "created_after", "op": "eq", "value": {"days_ago": 14}}]},
            {"name": "Lapsed members 45+ days", "match": "all", "rules": [{"field": "last_contacted_before", "op": "eq", "value": {"days_ago": 45}}]},
        ],
        "first_campaign": {"name": "Trial week offer", "template": "membership_offer", "segment": "Lapsed members 45+ days",
                           "variable_mapping": {"body": {"1": {"source": "name"}, "2": {"source": "fixed", "value": "annual plan"}, "3": {"source": "fixed", "value": "20%"}}}},
    },
    "clinic": {
        "title": "Clinic",
        "goal": "Answer questions about doctors, timings and fees, help patients book, and send appointment reminders.",
        "default_tone": "calm, reassuring and respectful",
        "questions": [
            "Which doctors and departments are available?",
            "What are the consultation fees and do you accept insurance?",
            "What are the clinic timings and emergency arrangements?",
            "How should patients prepare or reschedule?",
        ],
        "faq_topics": [{"topic": "doctors and departments", "answer_key": "services"}, {"topic": "fees and payment", "answer_key": "prices"}, {"topic": "timings", "answer_key": "hours"}, {"topic": "preparation and rescheduling"}],
        "templates": [
            {"name": "appointment_reminder", "category": "UTILITY", "body": "Hi {{1}}, a reminder: your visit with {{2}} is on {{3}}. Reply to reschedule.",
             "body_examples": ["Anita", "Dr. Mehta", "Tue 10 AM"], "footer": None},
            {"name": "checkup_reminder", "category": "UTILITY", "body": "Hi {{1}}, it is time for your {{2}} check-up. Book a slot with us any day this week.",
             "body_examples": ["Anita", "six-month"], "footer": None},
        ],
        "automations": [{"name": "Appointment request", "trigger": "incoming_message",
                         "texts": ["Thank you for contacting us. Tell us the doctor or department you need and we will confirm a slot."]}],
        "segments": [
            {"name": "New patients (last 30 days)", "match": "all", "rules": [{"field": "created_after", "op": "eq", "value": {"days_ago": 30}}]},
            {"name": "Not seen in 180+ days", "match": "all", "rules": [{"field": "last_contacted_before", "op": "eq", "value": {"days_ago": 180}}]},
        ],
        "first_campaign": {"name": "Check-up reminder", "template": "checkup_reminder", "segment": "Not seen in 180+ days",
                           "variable_mapping": {"body": {"1": {"source": "name"}, "2": {"source": "fixed", "value": "six-month"}}}},
    },
    "real_estate": {
        "title": "Real estate",
        "goal": "Qualify property enquiries, share listings and site-visit slots, and follow up with buyers and tenants.",
        "default_tone": "confident, helpful and direct",
        "questions": [
            "Which localities and property types do you cover?",
            "What is the typical price range and are there any current offers?",
            "How do site visits work and what documents are needed?",
            "What are your brokerage terms?",
        ],
        "faq_topics": [{"topic": "localities and listings", "answer_key": "services"}, {"topic": "pricing and offers", "answer_key": "prices"}, {"topic": "site visits"}, {"topic": "documents and brokerage", "answer_key": "policy"}],
        "templates": [
            {"name": "site_visit_confirmed", "category": "UTILITY", "body": "Hi {{1}}, your site visit to {{2}} is confirmed for {{3}}. We will share the directions.",
             "body_examples": ["Vikram", "Baner 2BHK", "Sunday 11 AM"], "footer": None},
            {"name": "new_listing_alert", "category": "MARKETING", "body": "Hi {{1}}, a new {{2}} just listed in {{3}}. Reply YES to see the details.",
             "body_examples": ["Vikram", "2BHK", "Baner"], "footer": "Reply STOP to opt out"},
        ],
        "automations": [{"name": "Enquiry qualification", "trigger": "incoming_message",
                         "texts": ["Thanks for your enquiry! Tell us your budget and preferred area, and we will send matching options."]}],
        "segments": [
            {"name": "New enquiries (last 7 days)", "match": "all", "rules": [{"field": "created_after", "op": "eq", "value": {"days_ago": 7}}]},
            {"name": "Hot leads", "match": "all", "rules": [{"field": "tag", "op": "has", "value": "hot-lead"}]},
        ],
        "first_campaign": {"name": "New listing alert", "template": "new_listing_alert", "segment": "Hot leads",
                           "variable_mapping": {"body": {"1": {"source": "name"}, "2": {"source": "fixed", "value": "2BHK"}, "3": {"source": "fixed", "value": "Baner"}}}},
    },
    "coaching_education": {
        "title": "Coaching & education",
        "goal": "Answer course and batch questions, book demo classes, and send fee and admission reminders.",
        "default_tone": "encouraging, clear and supportive",
        "questions": [
            "Which courses and batches do you run?",
            "What are the fees and instalment options?",
            "Do you offer demo classes or a trial period?",
            "What is your refund and deferral policy?",
        ],
        "faq_topics": [{"topic": "courses and batches", "answer_key": "services"}, {"topic": "fees and instalments", "answer_key": "prices"}, {"topic": "demo classes", "answer_key": "offers"}, {"topic": "refund and deferral", "answer_key": "policy"}],
        "templates": [
            {"name": "demo_class_booked", "category": "UTILITY", "body": "Hi {{1}}, your demo class for {{2}} is booked for {{3}}. Join on time!",
             "body_examples": ["Sneha", "JEE maths", "Sat 5 PM"], "footer": None},
            {"name": "admission_open", "category": "MARKETING", "body": "Hi {{1}}, admissions for the {{2}} batch are open till {{3}}. Limited seats.",
             "body_examples": ["Sneha", "weekend", "30 Jan"], "footer": "Reply STOP to opt out"},
        ],
        "automations": [{"name": "Course enquiry", "trigger": "incoming_message",
                         "texts": ["Welcome! Tell us the course you are interested in and we will share the batch details and a demo slot."]}],
        "segments": [
            {"name": "New enquiries (last 21 days)", "match": "all", "rules": [{"field": "created_after", "op": "eq", "value": {"days_ago": 21}}]},
            {"name": "Enquired but never joined", "match": "all", "rules": [{"field": "tag", "op": "has", "value": "hot-lead"}, {"field": "tag", "op": "not_has", "value": "enrolled"}]},
        ],
        "first_campaign": {"name": "Admissions open", "template": "admission_open", "segment": "Enquired but never joined",
                           "variable_mapping": {"body": {"1": {"source": "name"}, "2": {"source": "fixed", "value": "weekend"}, "3": {"source": "fixed", "value": "30 Jan"}}}},
    },
    "restaurant_cloud_kitchen": {
        "title": "Restaurant & cloud kitchen",
        "goal": "Take orders and questions about the menu, delivery areas and timings, and bring back regular customers.",
        "default_tone": "cheerful, quick and appetising",
        "questions": [
            "What are your best-selling dishes?",
            "Which areas do you deliver to and what is the minimum order?",
            "What are your opening hours and do you take table bookings?",
            "Which deals do you run on weekends?",
        ],
        "faq_topics": [{"topic": "menu and prices", "answer_key": "prices"}, {"topic": "delivery areas"}, {"topic": "hours and bookings", "answer_key": "hours"}, {"topic": "deals and combos", "answer_key": "offers"}],
        "templates": [
            {"name": "order_received", "category": "UTILITY", "body": "Hi {{1}}, we received your order {{2}}. It will reach you in about {{3}} minutes.",
             "body_examples": ["Arjun", "4512", "35"], "footer": None},
            {"name": "weekend_deal", "category": "MARKETING", "body": "Hi {{1}}, this weekend's offer: enjoy {{2}} on all combos and save {{3}}.",
             "body_examples": ["Arjun", "a free dessert", "15%"], "footer": "Reply STOP to opt out"},
        ],
        "automations": [{"name": "Menu and order start", "trigger": "incoming_message",
                         "texts": ["Hi, welcome! Reply MENU to see today's dishes, or tell us what you would like to order."]}],
        "segments": [
            {"name": "Ordered in the last 30 days", "match": "all", "rules": [{"field": "created_after", "op": "eq", "value": {"days_ago": 30}}]},
            {"name": "Lapsed 30+ days", "match": "all", "rules": [{"field": "last_contacted_before", "op": "eq", "value": {"days_ago": 30}}]},
        ],
        "first_campaign": {"name": "Weekend deal", "template": "weekend_deal", "segment": "Lapsed 30+ days",
                           "variable_mapping": {"body": {"1": {"source": "name"}, "2": {"source": "fixed", "value": "a free dessert"}, "3": {"source": "fixed", "value": "15%"}}}},
    },
    "d2c_retail": {
        "title": "D2C & retail",
        "goal": "Answer product, size and delivery questions, confirm orders, and send offers to customers who have not bought recently.",
        "default_tone": "friendly, helpful and brand-consistent",
        "questions": [
            "What are your top products and price points?",
            "How long does delivery take and what does it cost?",
            "What is your return and exchange policy?",
            "Which offers or launches are coming up?",
        ],
        "faq_topics": [{"topic": "products and sizes", "answer_key": "services"}, {"topic": "delivery times and charges"}, {"topic": "returns and exchanges", "answer_key": "policy"}, {"topic": "current offers", "answer_key": "offers"}],
        "templates": [
            {"name": "order_shipped", "category": "UTILITY", "body": "Hi {{1}}, good news! Your order {{2}} has shipped and will arrive by {{3}}.",
             "body_examples": ["Meera", "10452", "Friday"], "footer": None},
            {"name": "new_launch", "category": "MARKETING", "body": "Hi {{1}}, our new {{2}} collection is live. Get {{3}} off this week only.",
             "body_examples": ["Meera", "summer", "20%"], "footer": "Reply STOP to opt out"},
        ],
        "automations": [{"name": "Product and order help", "trigger": "incoming_message",
                         "texts": ["Thanks for reaching out! Tell us the product or your order number and we will help right away."]}],
        "segments": [
            {"name": "New customers (last 30 days)", "match": "all", "rules": [{"field": "created_after", "op": "eq", "value": {"days_ago": 30}}]},
            {"name": "Lapsed 90+ days", "match": "all", "rules": [{"field": "last_contacted_before", "op": "eq", "value": {"days_ago": 90}}]},
        ],
        "first_campaign": {"name": "Win-back launch", "template": "new_launch", "segment": "Lapsed 90+ days",
                           "variable_mapping": {"body": {"1": {"source": "name"}, "2": {"source": "fixed", "value": "summer"}, "3": {"source": "fixed", "value": "20%"}}}},
    },
    "other": {
        "title": "Other business",
        "goal": "Answer common questions, capture enquiries, and follow up with people who asked but did not buy.",
        "default_tone": "friendly and professional",
        "questions": [
            "What do you sell or offer, in one or two sentences?",
            "What are your prices or price ranges?",
            "What are your opening hours and where are you located?",
            "What is your refund or cancellation policy?",
        ],
        "faq_topics": [{"topic": "what you offer", "answer_key": "services"}, {"topic": "prices", "answer_key": "prices"}, {"topic": "timings and location", "answer_key": "hours"}, {"topic": "refunds and cancellations", "answer_key": "policy"}],
        "templates": [
            {"name": "enquiry_received", "category": "UTILITY", "body": "Hi {{1}}, thanks for your enquiry about {{2}}. We will get back to you shortly.",
             "body_examples": ["Sam", "our services"], "footer": None},
            {"name": "follow_up_offer", "category": "MARKETING", "body": "Hi {{1}}, still thinking about {{2}}? Reply to this message and we will help you decide.",
             "body_examples": ["Sam", "our offer"], "footer": "Reply STOP to opt out"},
        ],
        "automations": [{"name": "Enquiry capture", "trigger": "incoming_message",
                         "texts": ["Thanks for messaging us! Tell us what you need and we will get back to you."]}],
        "segments": [
            {"name": "New contacts (last 30 days)", "match": "all", "rules": [{"field": "created_after", "op": "eq", "value": {"days_ago": 30}}]},
            {"name": "Never contacted back", "match": "all", "rules": [{"field": "never_contacted", "op": "is_true", "value": None}]},
        ],
        "first_campaign": {"name": "Follow-up offer", "template": "follow_up_offer", "segment": "Never contacted back",
                           "variable_mapping": {"body": {"1": {"source": "name"}, "2": {"source": "fixed", "value": "our offer"}}}},
    },
}

INDUSTRIES = tuple(PLAYBOOKS)
