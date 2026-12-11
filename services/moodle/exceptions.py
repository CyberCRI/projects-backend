class MoodleAPIError(Exception):
    """Error returned by the Moodle web services API."""

    def __init__(self, error_code: str, message: str):
        self.error_code = error_code
        self.message = message
        super().__init__(f"{error_code}: {message}")
