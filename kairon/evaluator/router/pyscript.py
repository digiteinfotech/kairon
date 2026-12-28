from fastapi import APIRouter, Header, HTTPException

from kairon.api.models import Response
from kairon.evaluator.models import EvaluatorRequest
from kairon.evaluator.processor import EvaluatorProcessor
from kairon.shared.pyscript.script_auth import SCRIPT_HELPER_HEADER, script_helper_token_ok

router = APIRouter()


@router.post("/evaluate", response_model=Response)
def run_pyscript(request_data: EvaluatorRequest,
                 x_kairon_script_auth: str = Header(default="", alias=SCRIPT_HELPER_HEADER)):
    from kairon.shared.utils import Utility
    if not script_helper_token_ok(Utility.environment["security"]["secret_key"], x_kairon_script_auth):
        raise HTTPException(status_code=401, detail="Script authentication failed")
    response = EvaluatorProcessor.evaluate_pyscript(source_code=request_data.source_code,
                                                    predefined_objects=request_data.predefined_objects)
    return Response(data=response)
