from contextvars import ContextVar
import datetime
import logging
from typing import Optional
import uuid
import purepythonmilter as ppm

class MessageSchema(object):
    from_address: Optional[str]
    from_domain : Optional[str]

    to_address: Optional[str]
    to_domain : Optional[str]

    subject: Optional[str]

    client_ip: Optional[str]

    mailscanner_hostname: str

    spam_score: float
    mcp_score: float

    timestamp: datetime.datetime

    date: datetime.date
    size: float
    token: str

    mailq_id: str

    allowed: bool
    blocked: bool

    is_spam: bool
    is_mcp: bool
    is_rbl_listed: bool

    stored: bool
    scanned: bool
    allowed: bool
    allowed: bool

processed_message: ContextVar[MessageSchema] = ContextVar("processed_message", default=MessageSchema())

logger: logging.Logger

async def _on_connect(cmd: ppm.Connect) -> ppm.VerdictOrContinue:
    logger.info(f"On connect: args={cmd.connection_info_args}, macros={cmd.macros}")
    match cmd.connection_info_args:
        case ppm.ConnectionInfoArgsIPv4() | ppm.ConnectionInfoArgsIPv6():
            message_data: MessageSchema = processed_message.get(MessageSchema())
            message_data.client_ip = cmd.connection_info_args.addr
            message_data.timestamp = datetime.datetime.utcnow()
            processed_message.set(message_data)
        case _:
            logger.warning(
                "on_connect(): connection socket family is not IP, skip adding header "
                f"{cmd.connection_info_args}"
            )

    return ppm.Continue(
        manipulations=[
            ppm.AppendHeader(headername='X-MailGuardian-UUID', headertext=str(uuid.uuid4()))
        ]
    )

async def on_helo(cmd: ppm.Helo) -> None:
    logger.info(f"On HELO: hostname={cmd.hostname}, macros={cmd.macros}")


async def on_mail_from(cmd: ppm.MailFrom) -> None:
    message_data: MessageSchema = processed_message.get()
    if message_data:
        message_data.from_address = cmd.address
        processed_message.set(message_data)
    logger.info(
        f"On MAIL FROM: address={cmd.address}, esmtp_args={cmd.esmtp_args}, "
        f"macros={cmd.macros}"
    )


async def on_rcpt_to(cmd: ppm.RcptTo) -> None:
    message_data: MessageSchema = processed_message.get()
    if message_data:
        message_data.to_address = cmd.address
        processed_message.set(message_data)
    logger.info(
        f"On RCPT TO: address={cmd.address}, esmtp_args={cmd.esmtp_args}, "
        f"macros={cmd.macros}"
    )


async def on_data(cmd: ppm.Data) -> None:
    message_data: MessageSchema = processed_message.get()
    if message_data:
        message_data.mailq_id = cmd.macros.get('i', False)
        processed_message.set(message_data)
    logger.info(f"On DATA: macros={cmd.macros}")

async def _on_header(cmd: ppm.Header) -> None:
    logger.info(f"On header: name={cmd.name} text={cmd.text!r}, macros={cmd.macros}")

async def on_quit(cmd: ppm.Quit) -> None:
    message_data: MessageSchema = processed_message.get()
    if message_data:
        print(f'from={message_data.from_address}, to={message_data.to_address}, ip={message_data.client_ip}, time={message_data.timestamp}, id={message_data.mailq_id}')
    logger.info("On quit")

app: ppm.PurePythonMilter = ppm.PurePythonMilter(
    name='mailguardian_milter',
    hook_on_connect=_on_connect,
    hook_on_helo=on_helo,
    hook_on_mail_from=on_mail_from,
    hook_on_rcpt_to=on_rcpt_to,
    on_rcpt_to_include_rejected=True,
    hook_on_data=on_data,
    hook_on_header=_on_header,
    hook_on_quit=on_quit,
    can_add_headers=True,
)

logger = app.logger

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.run_server(host='127.0.0.1', port=9000)