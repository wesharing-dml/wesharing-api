"""seed english terms and labels

Revision ID: 20260709143000
Revises: 20260703110000
Create Date: 2026-07-09 14:30:00.000000
"""

from typing import Sequence, Union

from alembic import op


revision: str = "20260709143000"
down_revision: Union[str, None] = "20260703110000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TERM_KEYS = (
    "contract_terms_of_service_v1",
    "contract_privacy_policy_v1",
    "contract_location_based_terms_v1",
    "contract_standard_default",
    "booking_conditional_default",
    "event_participation_space_rules",
    "event_participation_event_rules",
    "pricing_level_benefit",
    "pricing_risk_surcharge",
    "pricing_community_fee",
    "pricing_deposit_refund_policy",
    "operation_safety_exit_fire",
    "operation_noise_cleanup",
    "operation_role_incident",
    "covenant_platform_common",
    "covenant_event_host_guest",
)


def upgrade() -> None:
    op.execute(
        """
        WITH en_terms(term_key, title, content) AS (
            VALUES
                (
                    'contract_terms_of_service_v1',
                    'Wesharing Terms of Service',
                    '<h2>Wesharing Terms of Service</h2><p>Please review and agree to the Wesharing Terms of Service before using the service.</p>'
                ),
                (
                    'contract_privacy_policy_v1',
                    'Wesharing Privacy Policy',
                    '<h2>Wesharing Privacy Policy</h2><p>This policy explains how Wesharing collects, uses, stores, and protects personal information for account, profile, space, and event services.</p>'
                ),
                (
                    'contract_location_based_terms_v1',
                    'Wesharing Location-Based Service Terms',
                    '<h2>Wesharing Location-Based Service Terms</h2><p>Please review the terms for using location-based services such as nearby spaces, events, and recommendations.</p>'
                ),
                (
                    'contract_standard_default',
                    'Standard Contract Terms',
                    '<p>These are the default terms used in the standard contract flow. Final wording is stored with the contract snapshot at signing.</p>'
                ),
                (
                    'booking_conditional_default',
                    'Default Conditional Approval Terms',
                    '<p>These are the default conditions applied when a booking requires conditional approval. Specific items are managed with the booking conditional terms snapshot.</p>'
                ),
                (
                    'event_participation_space_rules',
                    'I have reviewed the space use and safety rules.',
                    'I have reviewed and will follow the usage hours, entry method, safety rules, noise standards, cleanup requirements, and restoration standards provided by the space.'
                ),
                (
                    'event_participation_event_rules',
                    'I have reviewed the event operation and cleanup rules.',
                    'I have reviewed and will follow the operation rules, cleanup standards, adjustments, or conditional approval terms confirmed during the event proposal and approval process.'
                ),
                (
                    'pricing_level_benefit',
                    'Community Level Benefits',
                    'Discount benefits may be applied to the base fee based on trust records and community activity level.'
                ),
                (
                    'pricing_risk_surcharge',
                    'Risk Surcharge',
                    'An additional fee may be applied according to the estimated risk level based on the event proposal and space rules.'
                ),
                (
                    'pricing_community_fee',
                    'Community Operation Fee',
                    'This fee includes the cost of platform operation, space management, dispute response, and maintaining safety guidance.'
                ),
                (
                    'pricing_deposit_refund_policy',
                    'Deposit and Refund Terms',
                    'Deposit and refund terms must be displayed together on the payment page. This is currently operated as placeholder text until PG and settlement policies are finalized.'
                ),
                (
                    'operation_safety_exit_fire',
                    'I have checked the safety rules (emergency exit/fire).',
                    'I have checked the emergency exits, fire extinguishers, ventilation, and fire response routes.'
                ),
                (
                    'operation_noise_cleanup',
                    'I have checked the noise and cleanup standards.',
                    'I will follow the noise limits and restoration standards to prevent complaints from nearby users or residents.'
                ),
                (
                    'operation_role_incident',
                    'I have checked the operator role and incident response procedure.',
                    'I have checked the on-site operator role, contact flow, and reporting procedure for incidents.'
                ),
                (
                    'covenant_platform_common',
                    'Shared Platform Payment Covenant',
                    'We will keep the space safer and clearer before and after use, and will record and share issues without hiding them.'
                ),
                (
                    'covenant_event_host_guest',
                    'Event Operation Covenant',
                    'We will follow operating standards including food safety, cooking and operation flow, on-site guidance, and consideration for participants.'
                )
        )
        INSERT INTO terms (
            term_key,
            locale,
            term_type,
            category,
            title,
            content,
            is_required,
            is_active,
            sort_order,
            metadata_json,
            created_at,
            updated_at
        )
        SELECT
            ko.term_key,
            'en',
            ko.term_type,
            ko.category,
            en.title,
            en.content,
            ko.is_required,
            ko.is_active,
            ko.sort_order,
            ko.metadata_json,
            now(),
            now()
        FROM terms ko
        JOIN en_terms en ON en.term_key = ko.term_key
        WHERE ko.locale = 'ko'
          AND ko.deleted_at IS NULL
        ON CONFLICT (term_key, locale) DO UPDATE SET
            term_type = EXCLUDED.term_type,
            category = EXCLUDED.category,
            title = EXCLUDED.title,
            content = EXCLUDED.content,
            is_required = EXCLUDED.is_required,
            is_active = EXCLUDED.is_active,
            sort_order = EXCLUDED.sort_order,
            metadata_json = EXCLUDED.metadata_json,
            updated_at = now()
        """
    )


def downgrade() -> None:
    keys = ", ".join(f"'{key}'" for key in TERM_KEYS)
    op.execute(f"DELETE FROM terms WHERE locale = 'en' AND term_key IN ({keys})")
