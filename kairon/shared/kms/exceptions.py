from kairon.exceptions import AppException
from kairon.shared.kms.constants import KmsErrorCategory


class CustomerKeyError(AppException):
    """
    Error on the customer-key path. Carries exactly one category and, by construction,
    never a secret, ciphertext or provider message that could contain either.
    """

    def __init__(self, category: KmsErrorCategory):
        self.category = KmsErrorCategory(category)
        super().__init__(f"Customer key error: {self.category.value}")
