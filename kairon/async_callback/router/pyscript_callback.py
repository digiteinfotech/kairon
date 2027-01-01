from typing import Optional
from blacksheep import Router, Request, Response as BSResponse, json
from loguru import logger

from kairon.async_callback.auth import AuthError, CallbackAuthenticator
from kairon.async_callback.exceptions import CallbackException
from kairon.async_callback.processor import CallbackProcessor
from kairon.async_callback.utils import CallbackUtility
from kairon.exceptions import AppException
from kairon.shared.pyscript.script_auth import script_request_bot
from kairon.shared.callback.data_objects import PyscriptPayload
from kairon.shared.callback.data_objects import CallbackRequest


router = Router()


async def process_router_message(token: str, identifier: Optional[str] = None, req_type: str = 'GET', request: Request = None) -> BSResponse:
    """Process the incoming request for the callback."""
    if not request:
        raise AppException("Request is not valid!")

    data = {
        'type': req_type,
        'body': None,
        'params': {},
        'headers': {}
    }

    if request.query:
        data['params'].update({key: request.query.get(key) for key in request.query.keys()})

    try:
        data['headers'] = {key.decode(): value.decode() for key, value in request.headers.items()}
    except Exception as e:
        logger.exception('could not parse headers')

    try:
        req_data = None

        try:
            req_data = await request.json()
            logger.info('Request Body type: json')
        except Exception as e:
            logger.info('Request Body type: text')
            req_data = await request.read()
            if req_data and len(req_data) > 0:
                req_data = req_data.decode('utf-8')
            else:
                req_data = None

        if req_data:
            data.update({"body": req_data})

        request_source = request.scope.get("client", ["unknown"])[0]
        logger.info(f"Request source IP: {request_source}")
        logger.info(f"Data from request: {data}")
        print(request_source)

        data, message, error_code, response_type, redirect_url, trace_id= await CallbackProcessor.process_async_callback_request(
            token, identifier, data, request_source
        )

        if redirect_url:
            return CallbackUtility.redirect_response(redirect_url)

        return CallbackUtility.return_response(data, message, error_code, response_type, trace_id)
    except AppException as ae:
        logger.error(f"AppException: {ae}")
        return CallbackUtility.error_response(str(ae), 400)
    except CallbackException as cbe:
        logger.error(f"CallbackException: {cbe.error_message}")
        return CallbackUtility.error_response(str(cbe.error_message), cbe.status_code)
    except Exception as e:
        logger.exception(e)
        return CallbackUtility.error_response(str(e), 500)


@router.route("/callback/d/{identifier}/{token}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def execute_async_action(request: Request, identifier: str, token: str) -> BSResponse:
    return await process_router_message(token, identifier, request.method, request)


@router.route("/callback/s/{token}", methods=["POST", "PUT", "PATCH"])
async def execute_async_action_standalone(request: Request, token: str) -> BSResponse:
    return await process_router_message(token, None, request.method, request)

@router.post("/main_pyscript/execute-python")
async def trigger_restricted_python(payload: PyscriptPayload, request: Request):
    try:
        try:
            claims = await CallbackAuthenticator.verify(request)
        except AuthError as e:
            return json({"success": False, "error": str(e)}, status=401)
        # The token is minted for one bot; the script must run as that bot.
        if (claims.get("bot") or "") != script_request_bot(payload.predefined_objects):
            return json({"success": False, "error": "Script authentication failed"}, status=401)
        # Reject any other DYNAMIC token (chat-widget, client-config, etc.): only a token minted
        # for this route (purpose=pyscript, no access-limit scoping it elsewhere) may run scripts.
        if claims.get("purpose") != "pyscript" or claims.get("access-limit"):
            return json({"success": False, "error": "Script authentication failed"}, status=401)
        result = CallbackUtility.main_pyscript_handler({
            "source_code": payload.source_code,
            "predefined_objects": payload.predefined_objects or {}
        }, None, bind_host_helpers=False)
        return {"success": True, **result}
    except Exception as e:
        return json({"success": False, "error": str(e)}, status=422)

@router.post("/callback/handle_event")
async def handle_callback(
    request: Request,
    body: CallbackRequest
):
    await CallbackAuthenticator.verify(request)
    payload = body.data
    try:
        result = CallbackUtility.execute_script(
            payload.get("source_code"),
            payload.get("predefined_objects", {})
        )
        return {"statusCode": 200, "body": result}
    except Exception as e:
        return {"statusCode": 422, "body": str(e)}
