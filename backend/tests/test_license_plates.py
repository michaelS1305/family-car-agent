"""Plate policy and historical-idempotency contracts (no network)."""
import unittest
from uuid import uuid4
from license_plates import normalize, display
from vehicle_identity import VehicleIdentityError
import vehicle_lifecycle as lifecycle
from tests import test_vehicle_metadata as metadata


class PlateFormatTests(unittest.TestCase):
    def test_normalization_and_display(self):
        for value, raw, shown in [(' 00-123-45 ', '0012345', '00-123-45'),
                                  ('001-23-456', '00123456', '001-23-456')]:
            self.assertEqual(normalize(value), raw)
            self.assertEqual(display(raw), shown)
        for value in [None, 1234567, '', '123456', '123456789', '１２３４５６７',
                      '١٢٣٤٥٦٧', '123\t4567', '1234567\n', '12–34567', 'a1234567']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize(value)


class PlateLifecycleTests(unittest.TestCase):
    setUp = metadata.VehicleMetadataTests.setUp
    create = metadata.VehicleMetadataTests.create
    assert_error = metadata.VehicleMetadataTests.assert_error

    def test_http_conflict_is_business_error_without_other_family_details(self):
        from unittest.mock import patch
        with patch.object(lifecycle, 'create_vehicle', side_effect=VehicleIdentityError(
                'VEHICLE_LICENSE_PLATE_IN_USE', 'License plate is assigned to an active vehicle', 409)):
            response = self.client.post('/api/vehicles', json={**self.full, 'request_id':str(uuid4())})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['detail'], {
            'code':'VEHICLE_LICENSE_PLATE_IN_USE',
            'message':'License plate is assigned to an active vehicle'})

    def test_new_missing_rejected_and_canonical_retry(self):
        self.assert_error('INVALID_VEHICLE_LICENSE_PLATE',
                          lambda: self.create({'display_name': 'Old'}))
        key = uuid4()
        first = self.create(self.full, key)
        self.assertEqual(first.license_plate, '1234567')
        self.assertEqual(self.create({**self.full, 'license_plate': '1234567'}, key), first)

    def test_historical_digest_is_never_recomputed_from_current_row(self):
        key = uuid4()
        first = self.create(self.full, key)
        row, _, creator = self.conn.rows[(11, key)]
        legacy = lifecycle.VehicleCreationMetadata(**self.full).fingerprint()
        self.conn.rows[(11, key)] = (row, legacy, creator)
        row[9] = '9999999'  # A subsequent edit does not change the original request.
        self.assertEqual(self.create(self.full, key).vehicle_ref, first.vehicle_ref)
        self.assertEqual(self.conn.rows[(11, key)][1], legacy)
        self.assert_error('CREATION_IDEMPOTENCY_CONFLICT',
                          lambda: self.create({**self.full, 'license_plate': '1234567'}, key))

    def test_invalid_input_never_inserts(self):
        for value in ['123', '123456789', '１２３４５６７', '1/234567', '1234567\n']:
            self.assert_error('INVALID_VEHICLE_LICENSE_PLATE',
                              lambda: self.create({**self.full, 'license_plate': value}))
        self.assertEqual(self.conn.rows, {})
