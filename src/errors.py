class TravelanaError(Exception):
    """A message that can be shown in the Streamlit interface."""


class AccessDenied(TravelanaError):
    pass


class PlaceNotFound(TravelanaError):
    pass


class InvalidPlace(TravelanaError):
    def __init__(self, message, field):
        self.field = field
        super().__init__(message)


class Conflict(TravelanaError):
    pass


class SimilarNames(Conflict):
    def __init__(self, candidates):
        self.candidates = candidates
        super().__init__("Đã có địa điểm cùng tên trong tỉnh. Hãy đối chiếu trước khi thêm.")


class WriteUncertain(TravelanaError):
    pass
