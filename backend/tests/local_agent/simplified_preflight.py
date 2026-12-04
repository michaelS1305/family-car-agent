"""Offline evaluation preflight. Never invokes a provider or changes captured evidence."""
from datetime import timedelta

def verify_case(*,reference_at,database_as_of,expected_available=None,actual_available=None,
                selection_handle=None,offered_handles=(),prerequisite_succeeded=None):
    if reference_at.utcoffset() is None or database_as_of.utcoffset() is None:
        raise ValueError('AWARE_REFERENCE_CLOCK_REQUIRED')
    if abs(reference_at-database_as_of)>timedelta(seconds=5):
        raise ValueError('INCONSISTENT_REFERENCE_CLOCK')
    if expected_available is not None and (type(actual_available) is not bool or actual_available!=expected_available):
        raise ValueError('FIXTURE_AVAILABILITY_MISMATCH')
    if selection_handle is not None and (prerequisite_succeeded is not True or selection_handle not in offered_handles):
        raise ValueError('DEPENDENT_CASE_INCONCLUSIVE')
