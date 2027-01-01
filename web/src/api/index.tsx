import { baseUrl } from "./baseUrl";
import { SWRConfig } from "swr";
import { WsProvider } from "./WsProvider";
import axios from "axios";
import { ReactNode } from "react";
import { serverClock } from "@/lib/auto-view/serverClock";
import {
  getLoginUrl,
  isRedirectingToLogin,
  setRedirectingToLogin,
} from "./auth-redirect";

axios.defaults.baseURL = `${baseUrl}api/`;

/** Milliseconds. What took longer to arrive doesn't tell anymore what time it is. */
const QUICK = 1000;

type ApiProviderType = {
  children?: ReactNode;
  options?: Record<string, unknown>;
};

export function ApiProvider({ children, options }: ApiProviderType) {
  axios.defaults.headers.common = {
    "X-CSRF-TOKEN": 1,
    "X-CACHE-BYPASS": 1,
  };

  return (
    <SWRConfig
      value={{
        fetcher: async (key) => {
          const [path, params] = Array.isArray(key) ? key : [key, undefined];
          const askedAt = performance.now();
          const { data, headers } = await axios.get(path, { params });

          if (performance.now() - askedAt < QUICK) {
            serverClock.adjust(headers.date);
          }

          return data;
        },
        onError: (error, _key) => {
          if (
            error.response &&
            [401, 302, 307].includes(error.response.status)
          ) {
            // redirect to the login page if not already there
            const loginPage = error.response.headers.get("location") ?? "login";
            if (window.location.href !== loginPage && !isRedirectingToLogin()) {
              setRedirectingToLogin(true);
              window.location.href = getLoginUrl(loginPage);
            }
          }
        },
        ...options,
      }}
    >
      <WsWithConfig>{children}</WsWithConfig>
    </SWRConfig>
  );
}

type WsWithConfigType = {
  children: ReactNode;
};

function WsWithConfig({ children }: WsWithConfigType) {
  return <WsProvider>{children}</WsProvider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useApiHost() {
  return baseUrl;
}
