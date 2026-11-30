import unittest

from failure_explainer import explain_failure


class FailureExplainerTests(unittest.TestCase):
    def test_http_forbidden_explains_authentication(self):
        explanation, action = explain_failure("HTTP 403 Forbidden")
        self.assertIn("refused", explanation)
        self.assertIn("cookies", action)

    def test_html_response_suggests_extractor(self):
        explanation, action = explain_failure("Content-Type text/html")
        self.assertIn("web page", explanation)
        self.assertIn("Supported site", action)

    def test_unknown_error_has_action(self):
        explanation, action = explain_failure("unrecognized runtime error")
        self.assertTrue(explanation)
        self.assertTrue(action)

    def test_every_lab_failure_gets_a_specific_cause(self):
        from failure_explainer import classify_failure
        cases = {
            "ERROR: [generic] drm: This video is DRM protected": "drm",
            "Direct download was rejected: the link redirects in a loop (too many redirects) and never reaches a file": "redirect_loop",
            "ERROR: [generic] x: Unable to download webpage: HTTP Error 401: Unauthorized": "login",
            "Sign in to confirm you're not a bot": "login",
            "Direct download was rejected: 403 Client Error: Forbidden for url: http://h/a.mp4": "expired",
            "HTTP Error 404: Not Found": "gone",
            "No video was found in this web page. The video may need you": "no_video",
            "Found 2 possible video link(s) in the page, but none could be downloaded": "no_video",
            "ERROR: The extracted extension ('php') is unusual": "unsupported",
            "Download failed after 3 network attempts: Connection broken: IncompleteRead(38449 bytes read": "network",
            "Insufficient disk space: this download needs about 1.4 GB": "disk",
            "HTTP Error 429: Too Many Requests": "rate_limit",
            "ERROR: [download] Got error: HTTP Error 503: Service Unavailable. Giving up after 1 retries": "network",
            "both formats failed": "unknown",
        }
        for message, expected in cases.items():
            self.assertEqual(classify_failure(message), expected, message)

    def test_drm_is_not_called_a_generic_error(self):
        explanation, _ = explain_failure("This video is DRM protected")
        self.assertIn("copy-protected", explanation)


if __name__ == "__main__":
    unittest.main()
