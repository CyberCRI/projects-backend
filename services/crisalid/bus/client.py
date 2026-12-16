import json
import logging
import ssl
import time
from threading import Event

import jsonschema
import pika
from urllib3.util import parse_url

from services.crisalid.bus.constant import (
    CRISALID_MESSAGE_SCHEMA,
    CrisalidEventEnum,
    CrisalidTypeEnum,
)
from services.crisalid.models import CrisalidConfig, Structure

from .consumer import crisalid_consumer

context = ssl.create_default_context()


class CrisalidBusClient:
    """Class to connect to crisalid rabitmqt, and receive all event messages."""

    # queue create by ikg for send messages
    CRISALID_EXCHANGE = "graph"
    # routing keys ikg send events on, suffixed by a mode (".batch" or ".interactive")
    # the "#" matches zero or more words: with or without mode, and both modes
    CRISALID_ROUTING_KEYS = [
        f"event.{entity}.{event.value}.#"
        for entity in (
            "people.person",
            "structures.structure",
            "documents.document",
        )
        for event in CrisalidEventEnum
    ]

    def __init__(self, config: CrisalidConfig):
        self.config = config
        self._conn: pika.BlockingConnection | None = None
        self._channel: pika.channel.Channel | None = None
        self.logger = logging.getLogger(config.organization.code)
        self._stop_event: Event | None = None

    def parameters(self) -> dict | None:
        """generate parametrs for crislaid and check values"""

        # url is complte (ex: "http://crisalid:4325")
        # get url without port, and set port for pika
        url = parse_url(self.config.crisalidbus_url)
        parameters = {
            "host": url.host,
            "port": url.port,
            "user": self.config.crisalidbus_username,
            "password": self.config.crisalidbus_password,
            "ssl": url.scheme == "https",
        }
        if parameters["ssl"] and not parameters["port"]:
            parameters["port"] = 443
        elif not parameters["port"]:
            parameters.pop("port")

        if not all(parameters.values()):
            # safe remove password to not showing in log
            if parameters["password"]:
                parameters["password"] = "*" * 10
            self.logger.critical(
                "Can't instantiate CrisalidBus: invalid parameters, %s",
                parameters,
            )
            return None

        return parameters

    def connect(self):
        assert self._conn is None, "rabimqt is already started"

        parameters = self.parameters()
        if not parameters:
            return

        # we need to threading event to stop consumers
        # pika is not thread safe so...
        # https://pika.readthedocs.io/en/stable/faq.html#frequently-asked-questions
        self._stop_event = Event()

        retry = 1
        # run in loop to retry when connection is lost
        while not self._stop_event.is_set():
            try:
                self.logger.info("Create pika connection")

                credentials = pika.PlainCredentials(
                    parameters["user"], parameters["password"]
                )

                connection_parameters = {
                    "host": parameters["host"],
                    "port": parameters["port"],
                    "credentials": credentials,
                    "virtual_host": "/",
                    "heartbeat": 60,
                }
                if parameters["ssl"]:
                    connection_parameters["ssl_options"] = pika.SSLOptions(
                        context, parameters["host"]
                    )

                self._conn = pika.BlockingConnection(
                    pika.ConnectionParameters(**connection_parameters)
                )
                self._channel = self._conn.channel()
                exchange = self.CRISALID_EXCHANGE
                self._channel.exchange_declare(
                    exchange=exchange, exchange_type="topic", durable=True
                )

                # queue name in rabitmq
                queue_name = f"projects-backend.{self.config.organization.code.lower()}.{exchange}"
                self._channel.queue_declare(queue=queue_name, exclusive=True)
                for routing_key in self.CRISALID_ROUTING_KEYS:
                    self._channel.queue_bind(
                        exchange=exchange,
                        queue=queue_name,
                        routing_key=routing_key,
                    )

                self._channel.basic_consume(
                    queue=queue_name,
                    on_message_callback=self._dispatch,
                    auto_ack=True,
                )

                self.logger.info("Start channel Consuming")

                while not self._stop_event.is_set():
                    self._conn.process_data_events(time_limit=1)

            except pika.exceptions.ConnectionClosedByBroker:
                self.logger.error("Connection closed by crisalid broker")
            except pika.exceptions.AMQPChannelError as e:
                self.logger.error("Channel error: %s", str(e))
            except pika.exceptions.AMQPConnectionError as e:
                self.logger.error("Connection closed: %s", str(e))
            except pika.exceptions.AMQPError as e:
                self.logger.critical("Exceptions: %s", str(e))

            if self._stop_event.is_set():
                break

            # close the failed connection before retrying, or it leaks
            self._disconnect()

            # incremental retry (max 60s)
            retry = min(retry * 2, 60)
            time.sleep(retry)

        # ensure disconect after loop
        self._disconnect()

    def _disconnect(self):
        """disconnect rabitmqt connection"""
        if self._channel is not None:
            try:
                if self._channel.is_open:
                    self._channel.close()
            except pika.exceptions.AMQPError as e:
                self.logger.warning("Error while closing channel: %s", str(e))
            self._channel = None

        if self._conn is not None:
            try:
                if self._conn.is_open:
                    self._conn.close()
            except pika.exceptions.AMQPError as e:
                self.logger.warning("Error while closing connection: %s", str(e))
            self._conn = None

        self.logger.info("CrisalidBus connection closed")

    def stop(self):
        if self._stop_event is not None:
            self._stop_event.set()

    def __del__(self):
        # for disconnect when class is deleted
        self._disconnect()

    def _dispatch(
        self,
        chanel: pika.channel.Channel,
        method: pika.spec.Basic.Deliver,
        properties: pika.spec.BasicProperties,
        body: bytes,
    ):
        """Global callback to get message, and dispatch on every listener"""

        self.logger.info("Receive routingkey=%r", method.routing_key)
        self.logger.debug("body: %s", body)

        # all message sended is json binary "stringify"
        try:
            body_str = body.decode()
            payload = json.loads(body_str)
        except UnicodeDecodeError as e:
            self.logger.exception("Impossible to decode bytes body: %s", str(e))
            return
        except (TypeError, ValueError) as e:
            self.logger.exception("Impossible to decode json body: %s", str(e))
            return

        # validate schema
        try:
            jsonschema.validate(payload, CRISALID_MESSAGE_SCHEMA)
        except jsonschema.exceptions.ValidationError as e:
            self.logger.exception("Can't validate payload format: %s", str(e))
            return

        crisalid_type = payload["type"]
        # structure events type is the structure generic type
        if crisalid_type in Structure.GenericType:
            crisalid_type = CrisalidTypeEnum.STRUCTURE.value
        crisalid_event = payload["event"]
        if not crisalid_consumer[crisalid_type][crisalid_event]:
            self.logger.info(
                "Not listener for event: %s::%s", crisalid_type, crisalid_event
            )
            return

        event_callback = crisalid_consumer[crisalid_type][crisalid_event]
        self.logger.debug("Call %s", event_callback)

        fields = payload["fields"]
        event_callback(self.config.pk, fields)
