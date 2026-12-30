"use client";

import * as React from "react";
import { useEffect, useRef, useState } from "react";

import { getPostLoginUrl } from "@/api/auth-redirect";
import { cn } from "@/lib/utils";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { isMobile } from "react-device-detect";
import { isPWA } from "@/utils/isPWA";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import axios, { AxiosError } from "axios";
import { toast } from "sonner";
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
} from "@/components/ui/form";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { AuthContext } from "@/context/auth-context";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { LuExternalLink, LuFingerprint, LuShield } from "react-icons/lu";
import { MdLockOutline, MdArrowBack } from "react-icons/md";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { Card, CardContent } from "@/components/ui/card";
import { getPasskeyAssertion, isWebAuthnSupported } from "@/lib/webauthn";

type Stage = "credentials" | "totp" | "recovery" | "passkey";
type SecondFactor = "totp" | "webauthn";

const KEEP_KEY = "frigate-keep-logged-in";

/** As chosen the last time. Until then, only a phone or an installed app is taken for one's own. */
function wantsToStayLoggedIn() {
  const chosen = localStorage.getItem(KEEP_KEY);
  return chosen ? chosen === "true" : Boolean(isPWA) || isMobile;
}

type UserAuthFormProps = React.HTMLAttributes<HTMLDivElement>;

export function UserAuthForm({ className, ...props }: UserAuthFormProps) {
  const { t } = useTranslation(["components/auth", "common"]);
  const { getLocaleDocUrl } = useDocDomain();
  const [isLoading, setIsLoading] = useState(false);
  const [stage, setStage] = useState<Stage>("credentials");
  const [challenge, setChallenge] = useState<string>("");
  const [usernameForDisplay, setUsernameForDisplay] = useState<string>("");
  const [methods, setMethods] = useState<SecondFactor[]>([]);
  // bumped after a rejected code so the digit inputs start empty again
  const [totpAttempt, setTotpAttempt] = useState(0);
  const { login } = React.useContext(AuthContext);

  const fetcher = (path: string) => axios.get(path).then((res) => res.data);
  const { data } = useSWR("/auth/first_time_login", fetcher);
  const showFirstTimeLink = data?.admin_first_time_login === true;
  // older servers and those that don't offer it say nothing
  const keepDays: number = data?.keep_logged_in_days ?? 0;
  const [keepLoggedIn, setKeepLoggedIn] = useState(wantsToStayLoggedIn);

  const credSchema = z.object({
    user: z.string().min(1, t("form.errors.usernameRequired")),
    password: z.string().min(1, t("form.errors.passwordRequired")),
  });

  const credForm = useForm<z.infer<typeof credSchema>>({
    resolver: zodResolver(credSchema),
    mode: "onChange",
    defaultValues: { user: "", password: "" },
  });

  async function completeLogin() {
    const profileRes = await axios.get("/profile", { withCredentials: true });
    login({
      username: profileRes.data.username,
      role: profileRes.data.role || "viewer",
    });
    window.location.href = getPostLoginUrl();
  }

  function handleAxiosError(error: unknown) {
    if (axios.isAxiosError(error)) {
      const err = error as AxiosError;
      if (err.response?.status === 429) {
        toast.error(t("form.errors.rateLimit"), { position: "top-center" });
      } else if (err.response?.status === 401) {
        toast.error(t("form.errors.loginFailed"), { position: "top-center" });
      } else {
        toast.error(t("form.errors.unknownError"), { position: "top-center" });
      }
    } else {
      toast.error(t("form.errors.webUnknownError"), { position: "top-center" });
    }
  }

  const onCredSubmit = async (values: z.infer<typeof credSchema>) => {
    setIsLoading(true);
    try {
      const res = await axios.post(
        "/login",
        {
          user: values.user,
          password: values.password,
          keep_logged_in: keepDays > 0 && keepLoggedIn,
        },
        { headers: { "X-CSRF-TOKEN": 1 } },
      );
      // Two-factor required?
      if (res.data?.requires_2fa && res.data?.challenge) {
        setUsernameForDisplay(values.user);
        setChallenge(res.data.challenge);
        // older servers do not send methods; they only support TOTP
        const offered: SecondFactor[] = res.data.methods ?? ["totp"];
        setMethods(offered);
        setStage(
          offered.includes("webauthn") && isWebAuthnSupported()
            ? "passkey"
            : "totp",
        );
        setIsLoading(false);
        return;
      }
      await completeLogin();
    } catch (error) {
      handleAxiosError(error);
      setIsLoading(false);
    }
  };

  async function submit2FA(code: string) {
    setIsLoading(true);
    try {
      await axios.post(
        "/login/2fa",
        { challenge, code },
        { headers: { "X-CSRF-TOKEN": 1 } },
      );
      await completeLogin();
    } catch (error) {
      if (axios.isAxiosError(error) && error.response?.status === 401) {
        toast.error(t("twoFactor.invalidCode"), { position: "top-center" });
        setTotpAttempt((n) => n + 1);
      } else {
        handleAxiosError(error);
      }
      setIsLoading(false);
    }
  }

  async function submitPasskey() {
    setIsLoading(true);
    try {
      const begin = await axios.post(
        "/auth/webauthn/auth/begin",
        { username: usernameForDisplay, challenge_token: challenge },
        { headers: { "X-CSRF-TOKEN": 1 } },
      );
      const assertion = await getPasskeyAssertion(begin.data);
      if (!assertion) {
        toast.error(t("twoFactor.passkey.cancelled"), {
          position: "top-center",
        });
        setIsLoading(false);
        return;
      }
      await axios.post(
        "/auth/webauthn/auth/complete",
        {
          username: usernameForDisplay,
          credential: assertion,
          challenge_token: challenge,
        },
        { headers: { "X-CSRF-TOKEN": 1 } },
      );
      await completeLogin();
    } catch (error) {
      if (error instanceof DOMException) {
        // NotAllowedError: the user dismissed the prompt or it timed out
        toast.error(t("twoFactor.passkey.cancelled"), {
          position: "top-center",
        });
      } else if (axios.isAxiosError(error) && error.response?.status === 400) {
        toast.error(t("twoFactor.passkey.failed"), { position: "top-center" });
      } else {
        handleAxiosError(error);
      }
      setIsLoading(false);
    }
  }

  const backToCredentials = () => {
    setStage("credentials");
    setChallenge("");
    setMethods([]);
  };

  return (
    <div className={cn("grid grid-cols-1 gap-4", className)} {...props}>
      {stage === "credentials" && (
        <Form {...credForm}>
          <form
            onSubmit={credForm.handleSubmit(onCredSubmit)}
            className="space-y-4"
          >
            <FormField
              name="user"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
                    {t("form.user")}
                  </FormLabel>
                  <FormControl>
                    <Input
                      className="h-10 border-input bg-background"
                      autoFocus
                      autoCapitalize="off"
                      autoCorrect="off"
                      spellCheck="false"
                      placeholder="admin"
                      {...field}
                    />
                  </FormControl>
                </FormItem>
              )}
            />
            <FormField
              name="password"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
                    {t("form.password")}
                  </FormLabel>
                  <FormControl>
                    <Input
                      className="h-10 border-input bg-background"
                      type="password"
                      placeholder="••••••••••••"
                      {...field}
                    />
                  </FormControl>
                </FormItem>
              )}
            />
            {keepDays > 0 && (
              <div className="flex items-start gap-2.5">
                <Checkbox
                  id="keep-logged-in"
                  className="mt-0.5 size-5 shrink-0"
                  checked={keepLoggedIn}
                  aria-describedby="keep-logged-in-hint"
                  onCheckedChange={(checked) => {
                    setKeepLoggedIn(checked === true);
                    localStorage.setItem(KEEP_KEY, String(checked === true));
                  }}
                />
                <div className="space-y-0.5">
                  <Label
                    htmlFor="keep-logged-in"
                    className="cursor-pointer text-sm leading-6"
                  >
                    {t("form.keepLoggedIn")}
                  </Label>
                  <p
                    id="keep-logged-in-hint"
                    className="text-xs text-muted-foreground"
                  >
                    {t("form.keepLoggedInHint", { count: keepDays })}
                  </p>
                </div>
              </div>
            )}
            <Button
              variant="select"
              disabled={isLoading}
              className="h-10 w-full font-medium"
              aria-label={t("form.login")}
            >
              {isLoading ? (
                <>
                  <ActivityIndicator className="mr-2 h-4 w-4" />
                  {t("form.loggingIn")}
                </>
              ) : (
                <>
                  <MdLockOutline className="mr-2 size-4" />
                  {t("form.login")}
                </>
              )}
            </Button>
          </form>
        </Form>
      )}

      {stage === "totp" && (
        <TotpStep
          key={totpAttempt}
          username={usernameForDisplay}
          isLoading={isLoading}
          onSubmit={submit2FA}
          onUseRecovery={() => setStage("recovery")}
          onUsePasskey={
            methods.includes("webauthn") && isWebAuthnSupported()
              ? () => setStage("passkey")
              : undefined
          }
          onBack={backToCredentials}
        />
      )}

      {stage === "passkey" && (
        <PasskeyStep
          username={usernameForDisplay}
          isLoading={isLoading}
          onSubmit={submitPasskey}
          onUseTotp={
            methods.includes("totp") ? () => setStage("totp") : undefined
          }
          onBack={backToCredentials}
        />
      )}

      {stage === "recovery" && (
        <RecoveryStep
          username={usernameForDisplay}
          isLoading={isLoading}
          onSubmit={submit2FA}
          onBack={() => setStage("totp")}
        />
      )}

      {stage === "credentials" && showFirstTimeLink && (
        <Card className="mt-2 border-amber-500/20 bg-amber-500/5 p-3 text-center text-xs">
          <CardContent className="p-1">
            <p className="mb-2 font-medium text-amber-300">
              {t("form.firstTimeLogin")}
            </p>
            <a
              href={getLocaleDocUrl("configuration/authentication#onboarding")}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center text-amber-400 underline-offset-2 hover:underline"
            >
              {t("readTheDocumentation", { ns: "common" })}
              <LuExternalLink className="ml-1.5 size-3" />
            </a>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

// ── 2FA TOTP step ────────────────────────────────────────────────────────────

function TotpStep({
  username,
  isLoading,
  onSubmit,
  onUseRecovery,
  onUsePasskey,
  onBack,
}: {
  username: string;
  isLoading: boolean;
  onSubmit: (code: string) => void;
  onUseRecovery: () => void;
  onUsePasskey?: () => void;
  onBack: () => void;
}) {
  const { t } = useTranslation(["components/auth"]);
  const [digits, setDigits] = useState<string[]>(["", "", "", "", "", ""]);
  const refs = useRef<(HTMLInputElement | null)[]>([]);

  // auto-focus first digit
  useEffect(() => {
    refs.current[0]?.focus();
  }, []);

  function setDigit(i: number, v: string) {
    const sanitized = v.replace(/\D/g, "").slice(-1);
    const next = [...digits];
    next[i] = sanitized;
    setDigits(next);
    if (sanitized && i < 5) refs.current[i + 1]?.focus();
    if (sanitized && i === 5 && next.every((d) => d)) {
      onSubmit(next.join(""));
    }
  }

  function onKeyDown(i: number, e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Backspace" && !digits[i] && i > 0) {
      refs.current[i - 1]?.focus();
    } else if (e.key === "ArrowLeft" && i > 0) {
      refs.current[i - 1]?.focus();
    } else if (e.key === "ArrowRight" && i < 5) {
      refs.current[i + 1]?.focus();
    }
  }

  function onPaste(e: React.ClipboardEvent<HTMLInputElement>) {
    const text = e.clipboardData.getData("text").replace(/\D/g, "").slice(0, 6);
    if (text.length === 6) {
      e.preventDefault();
      setDigits(text.split(""));
      onSubmit(text);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-center">
        <div className="flex size-12 items-center justify-center rounded-full bg-primary/10">
          <LuShield className="size-6 text-primary" />
        </div>
      </div>
      <div className="space-y-1 text-center">
        <h2 className="text-base font-semibold">{t("twoFactor.title")}</h2>
        <p className="text-xs text-muted-foreground">
          {t("twoFactor.description", { username })}
        </p>
      </div>

      <div className="flex justify-center gap-2">
        {digits.map((d, i) => (
          <input
            key={i}
            ref={(el) => {
              refs.current[i] = el;
            }}
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={1}
            value={d}
            onChange={(e) => setDigit(i, e.target.value)}
            onKeyDown={(e) => onKeyDown(i, e)}
            onPaste={onPaste}
            className={cn(
              "h-12 w-10 min-w-0 rounded-md border-2 bg-background text-center font-mono text-xl font-semibold tabular-nums shadow-sm transition-all",
              d
                ? "border-primary text-foreground"
                : "border-input text-muted-foreground",
              "focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20",
            )}
            disabled={isLoading}
          />
        ))}
      </div>

      <Button
        variant="select"
        className="h-10 w-full font-medium"
        disabled={isLoading || digits.some((d) => !d)}
        onClick={() => onSubmit(digits.join(""))}
      >
        {isLoading ? (
          <>
            <ActivityIndicator className="mr-2 h-4 w-4" />
            {t("twoFactor.verifying")}
          </>
        ) : (
          t("twoFactor.verify")
        )}
      </Button>

      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 text-xs">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground"
        >
          <MdArrowBack className="size-3.5" /> {t("twoFactor.back")}
        </button>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          {onUsePasskey && (
            <button
              type="button"
              onClick={onUsePasskey}
              className="text-primary hover:underline"
            >
              {t("twoFactor.passkey.use")}
            </button>
          )}
          <button
            type="button"
            onClick={onUseRecovery}
            className="text-primary hover:underline"
          >
            {t("twoFactor.useRecoveryCode")}
          </button>
        </div>
      </div>
    </div>
  );
}

// ── Passkey step ─────────────────────────────────────────────────────────────

function PasskeyStep({
  username,
  isLoading,
  onSubmit,
  onUseTotp,
  onBack,
}: {
  username: string;
  isLoading: boolean;
  onSubmit: () => void;
  onUseTotp?: () => void;
  onBack: () => void;
}) {
  const { t } = useTranslation(["components/auth"]);

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-center">
        <div className="flex size-12 items-center justify-center rounded-full bg-primary/10">
          <LuFingerprint className="size-6 text-primary" />
        </div>
      </div>
      <div className="space-y-1 text-center">
        <h2 className="text-base font-semibold">
          {t("twoFactor.passkey.title")}
        </h2>
        <p className="text-xs text-muted-foreground">
          {t("twoFactor.passkey.description", { username })}
        </p>
      </div>

      <Button
        variant="select"
        className="h-10 w-full font-medium"
        disabled={isLoading}
        onClick={onSubmit}
        autoFocus
      >
        {isLoading ? (
          <>
            <ActivityIndicator className="mr-2 h-4 w-4" />
            {t("twoFactor.verifying")}
          </>
        ) : (
          <>
            <LuFingerprint className="mr-2 size-4" />
            {t("twoFactor.passkey.submit")}
          </>
        )}
      </Button>

      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 text-xs">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground"
        >
          <MdArrowBack className="size-3.5" /> {t("twoFactor.back")}
        </button>
        {onUseTotp && (
          <button
            type="button"
            onClick={onUseTotp}
            className="text-primary hover:underline"
          >
            {t("twoFactor.passkey.useTotp")}
          </button>
        )}
      </div>
    </div>
  );
}

// ── Recovery code step ───────────────────────────────────────────────────────

function RecoveryStep({
  username,
  isLoading,
  onSubmit,
  onBack,
}: {
  username: string;
  isLoading: boolean;
  onSubmit: (code: string) => void;
  onBack: () => void;
}) {
  const { t } = useTranslation(["components/auth"]);
  const [code, setCode] = useState("");

  function format(raw: string) {
    const clean = raw
      .replace(/[^A-Za-z0-9]/g, "")
      .toUpperCase()
      .slice(0, 12);
    return clean.replace(/^(.{4})(.{0,4})(.{0,4}).*/, (_m, a, b, c) =>
      [a, b, c].filter(Boolean).join("-"),
    );
  }

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-center">
        <div className="flex size-12 items-center justify-center rounded-full bg-amber-500/10">
          <LuShield className="size-6 text-amber-500" />
        </div>
      </div>
      <div className="space-y-1 text-center">
        <h2 className="text-base font-semibold">
          {t("twoFactor.recovery.title")}
        </h2>
        <p className="text-xs text-muted-foreground">
          {t("twoFactor.recovery.description", { username })}
        </p>
      </div>

      <Input
        autoFocus
        spellCheck={false}
        autoCapitalize="characters"
        placeholder="XXXX-XXXX-XXXX"
        value={code}
        onChange={(e) => setCode(format(e.target.value))}
        className="h-12 text-center font-mono text-lg tracking-widest"
        disabled={isLoading}
      />

      <Button
        variant="select"
        className="h-10 w-full font-medium"
        disabled={isLoading || code.length < 14}
        onClick={() => onSubmit(code)}
      >
        {isLoading ? (
          <>
            <ActivityIndicator className="mr-2 h-4 w-4" />
            {t("twoFactor.verifying")}
          </>
        ) : (
          t("twoFactor.recovery.submit")
        )}
      </Button>

      <p className="text-center text-[11px] text-muted-foreground">
        {t("twoFactor.recovery.singleUse")}
      </p>

      <button
        type="button"
        onClick={onBack}
        className="inline-flex w-full items-center justify-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        <MdArrowBack className="size-3.5" /> {t("twoFactor.recovery.back")}
      </button>
    </div>
  );
}
