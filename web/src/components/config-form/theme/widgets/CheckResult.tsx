import { ReactNode } from "react";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuCircleCheck } from "react-icons/lu";

type CheckResultProps = {
  isGood: boolean;
  /** What another program says about it. */
  details?: string;
  children: ReactNode;
};

/** What came out when a value was tried, below its field. */
export function CheckResult({ isGood, details, children }: CheckResultProps) {
  return (
    <div className="flex items-start gap-2 text-sm">
      {isGood ? (
        <LuCircleCheck className="mt-0.5 size-4 shrink-0 text-success" />
      ) : (
        <FaTriangleExclamation className="mt-0.5 size-4 shrink-0 text-yellow-500" />
      )}
      <div className="min-w-0">
        <p className="text-pretty">{children}</p>
        {details && (
          <p className="mt-0.5 text-xs text-muted-foreground [overflow-wrap:anywhere]">
            {details}
          </p>
        )}
      </div>
    </div>
  );
}
