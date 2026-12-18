"""plan feature switches, platform settings, new price list

Revision ID: 0004
Revises: 0003
Create Date: 2026-09-20 12:00:00

Adds `plans.features` / `plans.is_public` and the `platform_settings` table, and moves any *existing* plan rows onto the new price list and
feature switches once. From here on plans are edited in the admin console; the boot-time seed only inserts missing plans.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# Frozen on purpose. This is the plan list exactly as it stood when this migration was written (commit ba618c1). It must NOT import
# app.services.plan_catalog: that module changes over time (Phase 0 added Pro and Premium), and a migration that reads the live list
# would write different values depending on when it runs. Existing databases are already past 0004, so this only matters for a
# database rebuilt from migrations. Do not edit these values.
_PLANS_AT_0004 = [{'id': 'free',
  'name': 'Free',
  'price_monthly': None,
  'price_quarterly': None,
  'price_yearly': None,
  'is_default_trial': False,
  'is_public': False,
  'features': {'ai_agent': False,
               'conversation_analytics': False,
               'campaign_reports': False,
               'sales_reports': False,
               'assignment_rules': False,
               'api_access': False,
               'integrations': False},
  'quotas': {'max_whatsapp_numbers': 1,
             'max_team_members': 1,
             'max_automation_flows': 1,
             'max_contacts': 200,
             'max_broadcast_recipients_per_month': 20,
             'ai_replies_included_per_month': 0,
             'max_knowledge_sources': 0}},
 {'id': 'trial',
  'name': 'Free trial',
  'price_monthly': None,
  'price_quarterly': None,
  'price_yearly': None,
  'is_default_trial': True,
  'is_public': False,
  'features': {'ai_agent': True,
               'conversation_analytics': False,
               'campaign_reports': False,
               'sales_reports': False,
               'assignment_rules': False,
               'api_access': False,
               'integrations': False},
  'quotas': {'max_whatsapp_numbers': 1,
             'max_team_members': 3,
             'max_automation_flows': 5,
             'max_contacts': 1000,
             'max_broadcast_recipients_per_month': 20,
             'ai_replies_included_per_month': 200,
             'max_knowledge_sources': 2}},
 {'id': 'starter',
  'name': 'Starter',
  'price_monthly': 79900,
  'price_quarterly': 71900,
  'price_yearly': 63900,
  'is_default_trial': False,
  'is_public': True,
  'features': {'ai_agent': True,
               'conversation_analytics': True,
               'campaign_reports': True,
               'sales_reports': True,
               'assignment_rules': True,
               'api_access': True,
               'integrations': True},
  'quotas': {'max_whatsapp_numbers': 1,
             'max_team_members': 3,
             'max_automation_flows': 5,
             'max_contacts': 2000,
             'max_broadcast_recipients_per_month': 2000,
             'ai_replies_included_per_month': 500,
             'max_knowledge_sources': 3}},
 {'id': 'growth',
  'name': 'Growth',
  'price_monthly': 129900,
  'price_quarterly': 116900,
  'price_yearly': 103900,
  'is_default_trial': False,
  'is_public': True,
  'features': {'ai_agent': True,
               'conversation_analytics': True,
               'campaign_reports': True,
               'sales_reports': True,
               'assignment_rules': True,
               'api_access': True,
               'integrations': True},
  'quotas': {'max_whatsapp_numbers': 3,
             'max_team_members': 8,
             'max_automation_flows': 20,
             'max_contacts': 10000,
             'max_broadcast_recipients_per_month': 10000,
             'ai_replies_included_per_month': 2000,
             'max_knowledge_sources': 10}},
 {'id': 'scale',
  'name': 'Scale',
  'price_monthly': 599900,
  'price_quarterly': 539900,
  'price_yearly': 479900,
  'is_default_trial': False,
  'is_public': False,
  'features': {'ai_agent': True,
               'conversation_analytics': True,
               'campaign_reports': True,
               'sales_reports': True,
               'assignment_rules': True,
               'api_access': True,
               'integrations': True},
  'quotas': {'max_whatsapp_numbers': 10,
             'max_team_members': 20,
             'max_automation_flows': 50,
             'max_contacts': 50000,
             'max_broadcast_recipients_per_month': 50000,
             'ai_replies_included_per_month': 10000,
             'max_knowledge_sources': 25}},
 {'id': 'enterprise',
  'name': 'Enterprise',
  'price_monthly': None,
  'price_quarterly': None,
  'price_yearly': None,
  'is_default_trial': False,
  'is_public': True,
  'features': {'ai_agent': True,
               'conversation_analytics': True,
               'campaign_reports': True,
               'sales_reports': True,
               'assignment_rules': True,
               'api_access': True,
               'integrations': True},
  'quotas': {'max_whatsapp_numbers': 999999,
             'max_team_members': 999999,
             'max_automation_flows': 999999,
             'max_contacts': 999999,
             'max_broadcast_recipients_per_month': 999999,
             'ai_replies_included_per_month': 999999,
             'max_knowledge_sources': 999999}}]

revision: str = '0004'
down_revision: Union[str, None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('plans', sa.Column('features', sa.JSON(), nullable=False, server_default='{}'))
    op.add_column('plans', sa.Column('is_public', sa.Boolean(), nullable=False, server_default=sa.true()))
    op.create_table(
        'platform_settings',
        sa.Column('key', sa.String(length=64), nullable=False),
        sa.Column('value', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('key'),
    )

    plans = sa.table(
        'plans', sa.column('id', sa.String), sa.column('name', sa.String), sa.column('price_monthly', sa.Integer), sa.column('price_quarterly', sa.Integer),
        sa.column('price_yearly', sa.Integer), sa.column('quotas', sa.JSON), sa.column('features', sa.JSON), sa.column('is_public', sa.Boolean),
    )
    for p in _PLANS_AT_0004:  # only rows that already exist are touched; the seed inserts the rest
        op.execute(plans.update().where(plans.c.id == p['id']).values(
            name=p['name'], price_monthly=p['price_monthly'], price_quarterly=p['price_quarterly'], price_yearly=p['price_yearly'],
            quotas=p['quotas'], features=p['features'], is_public=p['is_public'],
        ))


def downgrade() -> None:
    op.drop_table('platform_settings')
    op.drop_column('plans', 'is_public')
    op.drop_column('plans', 'features')
