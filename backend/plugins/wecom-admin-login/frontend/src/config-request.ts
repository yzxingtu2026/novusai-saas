export function configRequestOptions() {
  return {
    baseURL: window.location.origin,
    showCodeMessage: false,
    showErrorMessage: false,
    skipAuthRecovery: true,
  };
}

export function connectionMessage(reason: unknown, fallback: string) {
  switch (reason) {
    case "config_conflict":
      return "configConflict";
    case "invalid_application":
      return "invalidApplication";
    case "invalid_callback_domain":
      return "invalidCallbackDomain";
    case "invalid_credentials":
      return "invalidCredentials";
    case "invalid_domain_proof":
      return "invalidProofFile";
    case "secret_required":
      return "secretForNewIdentity";
    case "untrusted_ip":
      return "untrustedIp";
    default:
      return fallback;
  }
}

export function requestFailure(cause: unknown, fallback: string) {
  const response =
    typeof cause === "object" && cause !== null && "response" in cause
      ? (cause.response as
          | { data?: { data?: { reason?: unknown } }; status?: number }
          | undefined)
      : undefined;
  switch (response?.status) {
    case 401:
      return "signInRequired";
    case 403:
      return "permissionDenied";
    case 429:
      return "retryLater";
    default:
      return connectionMessage(response?.data?.data?.reason, fallback);
  }
}
