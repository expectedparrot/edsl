// Standalone host for Coopr's default respondent controls. The outer app owns
// the interview cursor and files. React Hook Form owns just the current page.
import React, {useEffect} from "react";
import {createRoot, Root} from "react-dom/client";
import {FormProvider, useForm} from "react-hook-form";
import {zodResolver} from "@hookform/resolvers/zod";
import * as Q from "@respond/Questions";
import {SurveyProgress} from "@respond/SurveyProgress";
import {Instruction} from "@respond/Instructions";
import {SURVEY_COLUMN} from "@respond/surveyColumn";
import {createSingleQuestionValidationSchema} from "@respond/validation";

const controls = {
  budget: Q.ControlledBudgetQuestion, checkbox: Q.ControlledCheckBoxQuestion,
  checkbox_with_other: Q.ControlledCheckBoxWithOtherQuestion, checkbox_matrix: Q.ControlledCheckboxMatrixQuestion,
  date: Q.ControlledDateQuestion, date_time: Q.ControlledDateTimeQuestion, demand: Q.ControlledDemandQuestion,
  dict: Q.ControlledDictQuestion, distribution: Q.ControlledDistributionQuestion, dropdown: Q.ControlledDropdownQuestion,
  edit: Q.ControlledEditQuestion, email: Q.ControlledEmailQuestion, free_text: Q.ControlledFreeTextQuestion,
  likert_five: Q.ControlledLikertFiveQuestion, linear_scale: Q.ControlledLinearScaleQuestion,
  list: Q.ControlledListQuestion, matrix: Q.ControlledMatrixQuestion, multiple_choice: Q.ControlledMultipleChoiceQuestion,
  multiple_choice_with_other: Q.ControlledMultipleChoiceWithOtherQuestion, numerical: Q.ControlledNumericalQuestion,
  numerical_range: Q.ControlledNumericalRangeQuestion, rank: Q.ControlledRankQuestion,
  survey_message: Q.SurveyMessageQuestion, top_k: Q.ControlledTopKQuestion, url: Q.ControlledURLQuestion,
  yes_no: Q.ControlledYesNoQuestion,
};

function Page({question, draft, progress, onDraft, onAnswer}) {
  const name = question.question_name;
  const form = useForm({
    resolver: zodResolver(createSingleQuestionValidationSchema(question)),
    defaultValues: draft == null ? {} : {[name]: {answer: draft}},
    mode: "onBlur", reValidateMode: "onChange",
  });
  useEffect(() => {
    const sub = form.watch(() => onDraft(form.getValues(name + ".answer") ?? null));
    return () => sub.unsubscribe();
  }, [form, name, onDraft]);
  const [error, setError] = React.useState("");
  const Control = controls[question.question_type];
  return <div className="edsl-survey-container min-h-screen flex flex-col gap-4 pt-3 pb-8">
    <SurveyProgress inline className={SURVEY_COLUMN} progress={{type: "bar", fraction: progress, label: {type: "percent"}}}/>
    <FormProvider {...form}>
      <form className={"edsl-survey-content flex flex-col flex-grow gap-4 " + SURVEY_COLUMN}
        onSubmit={form.handleSubmit(values => setError(onAnswer(question.question_type === "survey_message"
          ? "continued" : values[name].answer) || ""))}>
        <fieldset className="flex flex-col gap-4 min-w-0 border-0 p-0 m-0">
          {question.instructions.map((text, i) => <Instruction key={i} instruction={{text}}/>)}
          <div className="edsl-survey-item" data-question-name={name}>
            <div className="edsl-question-container"><Control question={question} humanizeSchema={null}/></div>
          </div>
        </fieldset>
        {error && <p role="alert" className="edsl-error text-red-500 text-sm">{error}</p>}
        <div className="edsl-survey-nav flex justify-start">
          <button type="submit" className="edsl-next-button flex items-center gap-2 px-6 py-2.5 bg-green-700 hover:bg-green-800 transition-colors rounded-md text-white font-medium disabled:opacity-50">Next</button>
        </div>
      </form>
    </FormProvider>
  </div>;
}

let root: Root;
export function show(element, props) {
  root ??= createRoot(element);
  root.render(<Page key={props.sessionId + "/" + props.question.question_name} {...props}/>);
}
export function close() {
  root?.unmount();
  root = undefined;
}
