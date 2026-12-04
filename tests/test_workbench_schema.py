"""Independent algebraic boundary tests of the WP1 display contract."""

import copy
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from workbench_schema import (ABS_TOL, REL_TOL, ContractError, quantity, reference,
                              validate_ac, validate_quantity)
from test_workbench_adapter import response


class QuantityTests(unittest.TestCase):
    def value(self, value=1., **kwargs):
        return quantity(value, "V", "measured", "saved_DC", [reference("result.json", "/dc/VG")], **kwargs)

    def test_available_value_has_separate_kind_method_storage_and_access(self):
        q = self.value()
        self.assertEqual(q["availability"], "available")
        self.assertEqual(q["value_kind"], "measured")
        self.assertIsNone(q["missing_reason"])
        self.assertNotIn("raw_available", q)

    def test_null_reasons_are_preserved(self):
        for reason in ("not_measured", "not_found", "source_missing", "not_recorded", "not_applicable", "unknown", "invalid"):
            with self.subTest(reason=reason):
                self.assertEqual(self.value(None, reason=reason)["missing_reason"], reason)

    def test_conflicting_value_is_preserved_but_quarantined(self):
        q = self.value(4., integrity="conflict", availability="unavailable", reason="invalid")
        self.assertEqual(q["value"], 4.)
        self.assertEqual(q["availability"], "unavailable")
        q["availability"] = "available"
        with self.assertRaises(ContractError):
            validate_quantity(q)

    def test_unknown_finite_value_needs_a_reason(self):
        q = self.value(4., availability="unknown", reason="unknown", integrity="not_checked")
        self.assertEqual(q["missing_reason"], "unknown")

    def test_bool_nan_and_infinity_are_not_numbers(self):
        for v in (True, math.nan, math.inf, -math.inf):
            with self.subTest(value=v), self.assertRaises(ContractError):
                self.value(v)

    def test_available_null_or_number_without_storage_are_rejected(self):
        with self.assertRaises(ContractError):
            self.value(None, availability="available")
        q = self.value()
        q["stored_source_refs"] = []
        with self.assertRaises(ContractError):
            validate_quantity(q)


class AcValidationTests(unittest.TestCase):
    @staticmethod
    def _r01_flat_response(magnitude=2.):
        ac = response("missing")
        for sample in ac["samples"]:
            sample.update(gain_real=-magnitude, gain_imag=0., magnitude_V_per_V=magnitude,
                          magnitude_dB=20 * math.log10(magnitude), phase_deg=180.,
                          output_real_V=-magnitude, output_imag_V=0.)
        ac["reference"].update({k: ac["samples"][0][k] for k in
                               ("magnitude_V_per_V", "magnitude_dB", "phase_deg")})
        ac["cutoff"]["target_dB"] = ac["reference"]["magnitude_dB"] - 3
        return ac

    def test_r01_scalar_sum_boundary_is_accepted(self):
        ac = self._r01_flat_response()
        a, b = 2., 2. + 2.0005e-9
        delta, scale = abs(a-b), max(abs(a), abs(b))
        self.assertGreater(delta, max(ABS_TOL, REL_TOL * scale))
        self.assertLessEqual(delta, ABS_TOL + REL_TOL * scale)
        ac["samples"][2]["magnitude_V_per_V"] = b
        validate_ac(ac)

    def test_r01_scalar_inside_and_outside_sum_tolerance(self):
        for delta, accepted in ((1e-9, True), (2.01e-9, False)):
            ac = self._r01_flat_response()
            ac["samples"][2]["magnitude_V_per_V"] += delta
            with self.subTest(delta=delta):
                if accepted:
                    validate_ac(ac)
                else:
                    with self.assertRaises(ContractError):
                        validate_ac(ac)

    def test_r01_complex_difference_modulus_uses_sum_formula(self):
        for delta, accepted in ((2.0005e-9, True), (2.01e-9, False)):
            ac = self._r01_flat_response()
            sample = ac["samples"][2]
            expected = complex(-2. + .6*delta, .8*delta)
            difference = abs(complex(-2., 0) - expected)
            scale = max(2., abs(expected))
            self.assertEqual(difference <= ABS_TOL + REL_TOL*scale, accepted)
            sample.update(output_real_V=expected.real, output_imag_V=expected.imag)
            with self.subTest(delta=delta):
                if accepted:
                    validate_ac(ac)
                else:
                    with self.assertRaises(ContractError):
                        validate_ac(ac)

    def test_r01_near_zero_combined_absolute_relative_boundary(self):
        ac = self._r01_flat_response(1e-4)
        a, b = 1e-4, 1e-4 + 1.05e-12
        self.assertGreater(abs(a-b), max(ABS_TOL, REL_TOL*max(abs(a), abs(b))))
        self.assertLessEqual(abs(a-b), ABS_TOL + REL_TOL*max(abs(a), abs(b)))
        ac["samples"][2]["magnitude_V_per_V"] = b
        validate_ac(ac)

    def test_r01_zero_and_existing_normal_samples_are_unchanged(self):
        for mode in ("zero", "found", "missing", "rising"):
            ac = response(mode)
            before = copy.deepcopy(ac)
            validate_ac(ac)
            self.assertEqual(ac, before)

    def test_r01_dc_bias_comparison_keeps_its_existing_rule(self):
        from workbench_schema import close
        self.assertFalse(close(2., 2. + 2.0005e-9))
        self.assertTrue(close(1., 1. + 5e-8, rel=1e-7, absolute=1e-9))

    def test_plateau_and_first_crossing_are_accepted_without_modification(self):
        ac = response()
        before = copy.deepcopy(ac)
        validate_ac(ac)
        self.assertEqual(ac, before)

    def test_missing_bandwidth_is_valid_not_zero_or_infinity(self):
        ac = response("missing")
        validate_ac(ac)
        self.assertIsNone(ac["cutoff"]["upper_3dB_Hz"])

    def test_zero_gain_has_null_db_and_phase(self):
        validate_ac(response("zero"))
        ac = response("zero")
        ac["samples"][0]["phase_deg"] = 0
        with self.assertRaisesRegex(ContractError, "Zero gain"):
            validate_ac(ac)

    def test_phase_wrap_equivalence_is_accepted(self):
        ac = response()
        for s in ac["samples"]:
            s["phase_deg"] = -180.
        ac["reference"]["phase_deg"] = -180.
        validate_ac(ac)

    def test_reference_and_sample_phase_wrap_are_equivalent(self):
        ac = response()
        ac["reference"]["phase_deg"] = -180.
        validate_ac(ac)

    def test_invalid_reference_can_keep_real_diagnostic_samples(self):
        ac = response("rising")
        validate_ac(ac)
        self.assertFalse(ac["reference"]["valid"])

    def test_nonpositive_duplicate_and_unsorted_frequency_are_rejected(self):
        for value in (0, -1, 2, math.inf, True):
            ac = response()
            ac["samples"][2]["frequency_Hz"] = value
            with self.subTest(value=value), self.assertRaises(ContractError):
                validate_ac(ac)

    def test_missing_columns_and_partial_input_output_are_rejected(self):
        for key in ("gain_imag", "input_imag_V"):
            ac = response()
            del ac["samples"][2][key]
            with self.subTest(key=key), self.assertRaises(ContractError):
                validate_ac(ac)

    def test_inconsistent_complex_magnitude_db_phase_and_io_are_rejected(self):
        for key, value in (("gain_real", -9), ("magnitude_V_per_V", -1), ("magnitude_dB", 99),
                           ("phase_deg", 0), ("output_real_V", 9), ("gain_imag", math.nan)):
            ac = response()
            ac["samples"][2][key] = value
            with self.subTest(key=key), self.assertRaises(ContractError):
                validate_ac(ac)

    def test_optional_input_output_are_not_fabricated(self):
        ac = response()
        for s in ac["samples"]:
            for k in ("input_real_V", "input_imag_V", "output_real_V", "output_imag_V"):
                del s[k]
        validate_ac(ac)
        self.assertNotIn("input_real_V", ac["samples"][0])

    def test_reference_validity_cannot_be_overridden_by_saved_flag(self):
        ac = response("rising")
        ac["reference"]["valid"] = True
        with self.assertRaisesRegex(ContractError, "validity"):
            validate_ac(ac)

    def test_first_crossing_not_a_later_crossing(self):
        ac = response()
        ac["cutoff"]["bracket_Hz"] = [100, 1000]
        with self.assertRaisesRegex(ContractError, "first downward"):
            validate_ac(ac)

    def test_frozen_tolerances_accept_small_roundoff_and_reject_large_changes(self):
        ac = response()
        ac["samples"][2]["magnitude_V_per_V"] += ABS_TOL
        validate_ac(ac)
        ac["samples"][2]["magnitude_V_per_V"] += 10 * REL_TOL
        with self.assertRaises(ContractError):
            validate_ac(ac)


if __name__ == "__main__":
    unittest.main()
