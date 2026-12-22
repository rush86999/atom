import unittest
from decimal import ROUND_HALF_UP

from core.quote_payment_terms import evaluate_payment_terms


class PaymentInclusiveTests(unittest.TestCase):
    def _policy(self, **overrides):
        policy = {
            "id": "cad-parts-credit-card",
            "revision": 1,
            "method": "credit_card",
            "currency": "CAD",
            "allowed_categories": ["parts"],
            "max_total": "3000",
            "fee_from": "1000",
            "fee_rate": "0.024",
        }
        policy.update(overrides)
        return policy

    def _evaluate(self, policy, total, lines=None):
        return evaluate_payment_terms(
            policy,
            "credit_card",
            lines if lines is not None else [{"category": "parts"}],
            total,
            "CAD",
            2,
            ROUND_HALF_UP,
        )

    def test_fee_from_inclusive_cases_and_receipt(self):
        cases = (
            ("999.99", True, "not_from_fee_threshold",
             "999.99", "0.00", "999.99"),
            ("1000", True, "fee_applied",
             "1000.00", "24.00", "1024.00"),
            ("1000.01", True, "fee_applied",
             "1000.01", "24.00", "1024.01"),
            ("2999.99", True, "fee_applied",
             "2999.99", "72.00", "3071.99"),
            ("3000", True, "fee_applied",
             "3000.00", "72.00", "3072.00"),
            ("3000.01", False,
             "over_max_total: basis total 3000.01 exceeds max_total 3000",
             "3000.01", "0.00", "3000.01"),
        )
        expected_keys = {
            "eligible", "reason", "basis_total", "fee_amount",
            "final_total", "currency", "method", "policy_id",
            "revision", "fee_rate", "max_total", "fee_from",
        }
        for total, eligible, reason, basis, fee, final in cases:
            with self.subTest(total=total):
                receipt = self._evaluate(self._policy(), total)
                self.assertEqual(set(receipt), expected_keys)
                self.assertNotIn("fee_above", receipt)
                self.assertEqual(receipt["eligible"], eligible)
                self.assertEqual(receipt["reason"], reason)
                self.assertEqual(receipt["basis_total"], basis)
                self.assertEqual(receipt["fee_amount"], fee)
                self.assertEqual(receipt["final_total"], final)
                self.assertEqual(receipt["currency"], "CAD")
                self.assertEqual(receipt["method"], "credit_card")
                self.assertEqual(receipt["policy_id"], "cad-parts-credit-card")
                self.assertEqual(receipt["revision"], 1)
                self.assertEqual(receipt["fee_rate"], "0.024")
                self.assertEqual(receipt["max_total"], "3000")
                self.assertEqual(receipt["fee_from"], "1000")

    def test_fee_above_exclusive_behavior_and_receipt_shape_preserved(self):
        cases = (
            ("999.99", True, "not_above_fee_threshold",
             "999.99", "0.00", "999.99"),
            ("1000", True, "not_above_fee_threshold",
             "1000.00", "0.00", "1000.00"),
            ("1000.01", True, "fee_applied",
             "1000.01", "24.00", "1024.01"),
            ("3000", True, "fee_applied",
             "3000.00", "72.00", "3072.00"),
            ("3000.01", False,
             "over_max_total: basis total 3000.01 exceeds max_total 3000",
             "3000.01", "0.00", "3000.01"),
        )
        expected_keys = {
            "eligible", "reason", "basis_total", "fee_amount",
            "final_total", "currency", "method", "policy_id",
            "revision", "fee_rate", "max_total", "fee_above",
        }
        policy = self._policy()
        del policy["fee_from"]
        policy["fee_above"] = "1000"
        for total, eligible, reason, basis, fee, final in cases:
            with self.subTest(total=total):
                receipt = self._evaluate(policy, total)
                self.assertEqual(set(receipt), expected_keys)
                self.assertNotIn("fee_from", receipt)
                self.assertEqual(receipt["eligible"], eligible)
                self.assertEqual(receipt["reason"], reason)
                self.assertEqual(receipt["basis_total"], basis)
                self.assertEqual(receipt["fee_amount"], fee)
                self.assertEqual(receipt["final_total"], final)
                self.assertEqual(receipt["fee_above"], "1000")

    def test_policy_must_specify_exactly_one_threshold(self):
        both = self._policy(fee_above="1000")
        with self.assertRaises(ValueError):
            self._evaluate(both, "1000")

        neither = self._policy()
        del neither["fee_from"]
        with self.assertRaisesRegex(ValueError, "missing"):
            self._evaluate(neither, "1000")

    def test_fee_from_uses_same_numeric_validation_as_fee_above(self):
        for field in ("fee_above", "fee_from"):
            for bad_value in (None, True, "-0.01", "3000.01",
                              "NaN", "not-a-number"):
                policy = self._policy()
                del policy["fee_from"]
                policy[field] = bad_value
                with self.subTest(field=field, bad_value=bad_value):
                    with self.assertRaises(ValueError):
                        self._evaluate(policy, "1000")

        at_max = self._evaluate(self._policy(fee_from="3000"), "3000")
        self.assertTrue(at_max["eligible"])
        self.assertEqual(at_max["fee_amount"], "72.00")
        self.assertEqual(at_max["fee_from"], "3000")

    def test_separate_service_business_same_input_with_labour(self):
        lines = [{"category": "labour", "amount": "1000"}]

        parts_receipt = self._evaluate(self._policy(), "1000", lines)
        self.assertFalse(parts_receipt["eligible"])
        self.assertTrue(parts_receipt["reason"].startswith(
            "disallowed_category:"))

        service_policy = {
            "id": "service-labour-credit-card",
            "revision": 2,
            "method": "credit_card",
            "currency": "CAD",
            "allowed_categories": ["labour"],
            "max_total": "3000",
            "fee_from": "1000",
            "fee_rate": "0.024",
        }
        service_receipt = self._evaluate(service_policy, "1000", lines)
        self.assertTrue(service_receipt["eligible"])
        self.assertEqual(service_receipt["reason"], "fee_applied")
        self.assertEqual(service_receipt["basis_total"], "1000.00")
        self.assertEqual(service_receipt["fee_amount"], "24.00")
        self.assertEqual(service_receipt["final_total"], "1024.00")
        self.assertEqual(service_receipt["policy_id"],
                         "service-labour-credit-card")
        self.assertEqual(service_receipt["revision"], 2)
        self.assertEqual(service_receipt["fee_from"], "1000")
        self.assertNotIn("fee_above", service_receipt)


if __name__ == "__main__":
    unittest.main()
