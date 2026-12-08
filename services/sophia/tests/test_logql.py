"""Tests for the LogQL builder."""

from logql import build_logql

ERROR_FILTER = r'|~ "(?i)error|failed|crash|panic|exception|traceback|\b5\d\d\b"'


class TestBuildLogql:
    def test_detects_service_name(self):
        assert build_logql("why is athena slow?") == '{namespace="microservices", app="athena"}'

    def test_service_detection_is_case_insensitive(self):
        assert build_logql("PYTHIA is down") == '{namespace="microservices", app="pythia-api"}'

    def test_no_service_defaults_to_namespace(self):
        assert build_logql("what is happening?") == '{namespace="microservices"}'

    def test_error_filter_appended_for_service_errors(self):
        ql = build_logql("what errors did athena hit?")
        assert ql == f'{{namespace="microservices", app="athena"}} {ERROR_FILTER}'

    def test_error_filter_appended_without_service(self):
        ql = build_logql("is there a panic anywhere?")
        assert ql == f'{{namespace="microservices"}} {ERROR_FILTER}'

    def test_error_filter_for_http_500(self):
        ql = build_logql("any 500s on hermes?")
        assert ql == f'{{namespace="microservices", app="hermes"}} {ERROR_FILTER}'

    def test_no_error_filter_for_plain_question(self):
        assert build_logql("tell me about pythia") == '{namespace="microservices", app="pythia-api"}'