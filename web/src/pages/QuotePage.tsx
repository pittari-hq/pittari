import { useRef, useState, type FormEvent, type ReactNode } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { Check } from "lucide-react";
import { api, type QuoteRequest } from "../api";
import { useAuth } from "../context/AuthContext";
import { FlowShell } from "../components/Shell";
import {
  Button,
  cx,
  ErrorText,
  errorMessage,
  Loading,
  TextField,
  Title,
} from "../components/ui";
import {
  DATA_TYPES,
  DATASET_SIZES,
  INDUSTRIES,
  LANGUAGES,
} from "../data/quoteRequest";
import { HOW_IT_WORKS_PATH, SIGN_IN, START_PATH } from "../lib/routes";

/** One question. A square marks "pick any", a circle marks "pick one". */
function Choices<T extends string>({
  question,
  hint,
  options,
  value,
  multiple,
  missing,
  onChange,
}: {
  question: string;
  hint?: string;
  options: readonly T[];
  value: readonly T[];
  multiple?: boolean;
  missing: boolean;
  onChange: (next: T[]) => void;
}) {
  return (
    <fieldset>
      <legend className="text-sm text-paper">
        {question}
        {hint && <span className="ml-2 text-[13px] text-mute">{hint}</span>}
      </legend>
      <div className="mt-3 flex flex-wrap gap-2">
        {options.map((option) => {
          const on = value.includes(option);
          return (
            <label
              key={option}
              className={cx(
                "relative flex min-h-9 cursor-pointer items-center gap-2 rounded-lg border px-3 py-1.5 text-[13px] transition-colors",
                "has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-fit",
                on
                  ? "border-fit/60 bg-fit/10 text-paper"
                  : "border-line bg-panel text-mute hover:text-paper",
              )}
            >
              <input
                type={multiple ? "checkbox" : "radio"}
                name={question}
                checked={on}
                onChange={() =>
                  onChange(
                    !multiple
                      ? [option]
                      : on
                        ? value.filter((v) => v !== option)
                        : [...value, option],
                  )
                }
                className="sr-only"
              />
              <span
                aria-hidden
                className={cx(
                  "flex size-3.5 shrink-0 items-center justify-center border",
                  multiple ? "rounded-[4px]" : "rounded-full",
                  on ? "border-fit bg-fit text-ink" : "border-dim",
                )}
              >
                {on &&
                  (multiple ? (
                    <Check className="size-2.5" strokeWidth={4} />
                  ) : (
                    <span className="size-1.5 rounded-full bg-ink" />
                  ))}
              </span>
              {option}
            </label>
          );
        })}
      </div>
      {missing && (
        <Missing>{multiple ? "Choose at least one." : "Choose one."}</Missing>
      )}
    </fieldset>
  );
}

function Missing({ children }: { children: ReactNode }) {
  return (
    <div data-missing className="mt-2">
      <ErrorText>{children}</ErrorText>
    </div>
  );
}

/** For data that isn't code: what they have, so surrender.AI can come back with a quote. */
export function QuotePage() {
  const navigate = useNavigate();
  const { user, loading, refreshUser } = useAuth();
  const form = useRef<HTMLFormElement>(null);

  const [fullName, setFullName] = useState("");
  const [size, setSize] = useState<QuoteRequest["datasetSize"][]>([]);
  const [dataTypes, setDataTypes] = useState<QuoteRequest["dataTypes"]>([]);
  const [industries, setIndustries] = useState<QuoteRequest["industries"]>([]);
  const [language, setLanguage] = useState<QuoteRequest["primaryLanguage"][]>(
    [],
  );
  const [permission, setPermission] = useState<("Yes" | "No")[]>([]);

  // Nothing is marked as missing until they try to send it.
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (loading) {
    return (
      <FlowShell>
        <Loading />
      </FlowShell>
    );
  }
  if (!user) return <Navigate to={START_PATH} state={SIGN_IN} replace />;
  if (user.quoteRequestedAt) return <Navigate to={HOW_IT_WORKS_PATH} replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const name = fullName.trim();
    if (
      !name ||
      !size.length ||
      !dataTypes.length ||
      !industries.length ||
      !language.length ||
      !permission.length
    ) {
      setTried(true);
      // Once the messages are on the page, go to the first one.
      requestAnimationFrame(() =>
        form.current
          ?.querySelector("[data-missing]")
          ?.parentElement?.scrollIntoView?.({
            behavior: "smooth",
            block: "center",
          }),
      );
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.requestQuote({
        fullName: name,
        datasetSize: size[0],
        dataTypes,
        industries,
        primaryLanguage: language[0],
        canLicense: permission[0] === "Yes",
      });
      await refreshUser();
      navigate(HOW_IT_WORKS_PATH, { replace: true });
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };

  return (
    <FlowShell back={HOW_IT_WORKS_PATH}>
      <Title sub="We provide custom quotes for data that isn't code.">
        Get a custom quote
      </Title>
      <form ref={form} noValidate onSubmit={submit} className="space-y-9">
        <div>
          <TextField
            label="Full name"
            autoComplete="name"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
          />
          {tried && !fullName.trim() && <Missing>Enter your name.</Missing>}
        </div>
        <Choices
          question="What is the size of your total dataset?"
          hint="Ballpark is OK"
          options={DATASET_SIZES}
          value={size}
          onChange={setSize}
          missing={tried && !size.length}
        />
        <Choices
          question="What types of data does it include?"
          multiple
          options={DATA_TYPES}
          value={dataTypes}
          onChange={setDataTypes}
          missing={tried && !dataTypes.length}
        />
        <Choices
          question="What industries is it from?"
          multiple
          options={INDUSTRIES}
          value={industries}
          onChange={setIndustries}
          missing={tried && !industries.length}
        />
        <Choices
          question="What is the primary language of the dataset?"
          options={LANGUAGES}
          value={language}
          onChange={setLanguage}
          missing={tried && !language.length}
        />
        <Choices
          question="Do you have permission to license the data?"
          options={["Yes", "No"] as const}
          value={permission}
          onChange={setPermission}
          missing={tried && !permission.length}
        />
        <div className="space-y-3">
          <ErrorText>{error}</ErrorText>
          <Button type="submit" full busy={busy}>
            Request a quote
          </Button>
        </div>
      </form>
    </FlowShell>
  );
}
