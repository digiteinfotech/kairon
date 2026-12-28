from fastapi import APIRouter, Security

from kairon.api.models import Response
from kairon.evaluator.models import EvaluatorRequest
from kairon.evaluator.processor import EvaluatorProcessor
from kairon.shared.auth import Authentication
from kairon.shared.constants import CHAT_ACCESS
from kairon.shared.models import User

router = APIRouter()


@router.post("/{bot}/evaluate", response_model=Response)
def run_pyscript(bot: str, request_data: EvaluatorRequest,
                 current_user: User = Security(Authentication.get_current_user_and_bot, scopes=CHAT_ACCESS)):
    response = EvaluatorProcessor.evaluate_pyscript(source_code=request_data.source_code,
                                                    predefined_objects=request_data.predefined_objects)
    return Response(data=response)
