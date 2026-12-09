import { Check } from "lucide-react";

const STEPS = [
  { id: 1, label: "Claim & Account" },
  { id: 2, label: "Agreements" },
  { id: 3, label: "How It Works" },
  { id: 4, label: "Repo Access" },
  { id: 5, label: "Estimate & Tasks" },
];

export function OnboardingStepper({ currentStep }: { currentStep: number }) {
  return (
    <nav aria-label="Onboarding progress" className="w-full max-w-4xl mx-auto mb-8">
      <ol className="grid grid-cols-5 gap-2">
        {STEPS.map((step) => {
          const done = step.id < currentStep;
          const active = step.id === currentStep;
          return (
            <li key={step.id} className="flex flex-col items-center text-center gap-1.5">
              <div className="w-full flex items-center">
                <div
                  className={`h-0.5 flex-1 ${
                    step.id === 1 ? "bg-transparent" : done || active ? "bg-emerald-600" : "bg-stone-200"
                  }`}
                />
                <div
                  className={`w-7 h-7 rounded-full flex items-center justify-center text-xs font-mono font-semibold transition-colors ${
                    done
                      ? "bg-emerald-600 text-white"
                      : active
                        ? "bg-[#111318] text-white ring-4 ring-stone-200"
                        : "bg-white text-stone-400 border border-stone-200"
                  }`}
                >
                  {done ? <Check className="w-3.5 h-3.5" /> : step.id}
                </div>
                <div
                  className={`h-0.5 flex-1 ${
                    step.id === STEPS.length ? "bg-transparent" : done ? "bg-emerald-600" : "bg-stone-200"
                  }`}
                />
              </div>
              <span
                className={`text-[11px] font-medium ${
                  active ? "text-[#111318]" : done ? "text-emerald-700" : "text-stone-400"
                }`}
              >
                {step.label}
              </span>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
