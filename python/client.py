from collections.abc import Callable, Iterator

from connectrpc.code import Code
from connectrpc.errors import ConnectError

from compassiot.authenticate.v1.definition_pb import AuthenticateRequest
from compassiot.gateway.v1.gateway_connect import ServiceClientSync


HOST = "https://api.compassiot.cloud"
SECRET = "__INSERT_YOUR_COMPASSIOT_API_KEY__"
TIMEOUT_SEC = 60 * 25  # used by retryStream
SHORT_TIMEOUT_MS = 1000 * 60 * 5


def create_gateway_client() -> ServiceClientSync:
	auth_client = ServiceClientSync(HOST)
	return ServiceClientSync(HOST, interceptors=[AccessTokenInterceptor(auth_client, SECRET)])


class AccessTokenInterceptor:
	"""
	Exchanges the API key for an access token, sends it with every call, and
	fetches a new one when a unary call is rejected as unauthenticated.
	"""

	def __init__(self, auth_client: ServiceClientSync, secret: str) -> None:
		self.auth_client = auth_client
		self.secret = secret
		self._refresh_access_token()

	def _refresh_access_token(self) -> None:
		response = self.auth_client.authenticate(AuthenticateRequest(token=self.secret))
		self.access_token = response.access_token

	def _set_auth_header(self, ctx) -> None:
		ctx.request_headers["authorization"] = "Bearer %s" % (self.access_token)

	def intercept_unary_sync(self, call_next, request, ctx):
		self._set_auth_header(ctx)
		try:
			return call_next(request, ctx)
		except ConnectError as error:
			if error.code != Code.UNAUTHENTICATED:
				raise
			self._refresh_access_token()
			self._set_auth_header(ctx)
			return call_next(request, ctx)

	def intercept_server_stream_sync(self, call_next, request, ctx):
		self._set_auth_header(ctx)
		return call_next(request, ctx)


def retry_stream(stream: Callable[[], Iterator]) -> Iterator:
	"""
	Keeps a server-streaming RPC alive indefinitely.

	Streams are opened with a deadline (e.g. SHORT_TIMEOUT_MS), so
	DEADLINE_EXCEEDED is the normal end-of-cycle signal and the stream is simply
	reopened. The deadline also ends a stream that hangs on a dead connection.
	"""
	generator = stream()
	while True:
		received_any = False
		try:
			for response in generator:
				received_any = True
				yield response
			# Server ended the stream cleanly — reopen it.
			generator = stream()
		except ConnectError as error:
			if error.code == Code.DEADLINE_EXCEEDED:
					if received_any:
						print("DeadlineExceeded, retrying stream")
					else:
						print("DeadlineExceeded with no data received, retrying stream")
					generator = stream()
					continue
			else:
					raise error
