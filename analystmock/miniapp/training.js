const MIXED_TRAINING = "Смешанная тренировка";
const VACANCY_TRAINING = "По вакансии";
const SHORT_QUESTION_COUNT = 5;
const SKILL_QUESTION_COUNT = 10;
const trainingMessages = {
  start: "Готовлю вопросы…",
  start_vacancy: "Готовлю вопросы по вакансии…",
  answer: "Разбираю ответ…",
  next: "Открываю следующий вопрос…",
  cancel: "Останавливаю тренировку…",
  review: "Ревьюер перепроверяет ответ…",
};
let trainingView = "session";
let trainingBusy = false;

function actionButton(label, classname, click) {
  const button = element("button", classname, label);
  button.type = "button";
  button.addEventListener("click", click);
  return button;
}

function setTrainingStatus(message, error = false) {
  const status = $("training-status");
  status.textContent = message;
  status.classList.toggle("training-error", error);
  status.hidden = !message;
}

function viewTraining(view = "session") {
  showPage("practice");
  if (trainingBusy) return;
  const changed = trainingView !== view;
  trainingView = view;
  setTrainingStatus("");
  if (changed || !$("training-content").firstChild) renderTraining();
}

function beginQuickTraining() {
  const { active, modes } = profile.training;
  if (active || !modes.includes(MIXED_TRAINING)) {
    viewTraining();
  } else {
    train({ action: "start", topic: MIXED_TRAINING });
  }
}

function setTrainingBusy(busy) {
  trainingBusy = busy;
  $("training-content").setAttribute("aria-busy", String(busy));
  $("training").disabled = busy;
  $("direction").disabled = busy || Boolean(profile.training.active);
  for (const control of $("training-content").querySelectorAll("button, textarea")) {
    control.disabled = busy;
  }
  for (const control of $("skill-cards").querySelectorAll(".skill-practice")) {
    control.disabled = busy || Boolean(profile.training.active);
  }
}

function updateTraining(updated, command) {
  const draft = $("training-content").querySelector("textarea");
  const roleChanged = profile.role !== updated.role;
  profile = updated;
  const latest = profile.history[0];
  if (roleChanged) {
    trainingView = "session";
  } else if (command.action === "answer" && latest?.id === command.session_id && latest.status === "completed") {
    trainingView = "complete";
  }
  renderProfile();
  renderTraining();
  const lastReview = $("summary-last-review");
  if (command.action === "review" && lastReview) lastReview.open = true;
  const field = $("training-content").querySelector("textarea");
  if (!roleChanged && draft && field && draft.dataset.draftKey === field.dataset.draftKey) {
    field.value = draft.value;
    const details = field.closest("details");
    if (details) details.open = true;
  }
  jobsOpened = false;
  if (roleChanged) {
    jobsRequest?.abort();
    $("jobs").replaceChildren();
    if (!$("vacancies").hidden) {
      jobsOpened = true;
      loadJobs(currentScope || "all");
    }
  }
}

async function train(command) {
  if (trainingBusy) return;
  if (command.action !== "review") trainingView = "session";
  if (command.action === "start" || command.action === "start_vacancy") {
    command = { ...command, role: profile.role };
  }
  showPage("practice");
  setTrainingBusy(true);
  const message = command.question_count === SKILL_QUESTION_COUNT
    ? "Готовлю 10 вопросов по навыку…"
    : trainingMessages[command.action];
  setTrainingStatus(message);
  try {
    const updated = demo ? applyDemoTraining(command) : (await api("training", { command })).profile;
    updateTraining(updated, command);
    setTrainingStatus(command.action === "cancel" ? "Тренировка остановлена. Ответы сохранены." : "");
    if (["answer", "review"].includes(command.action) && trainingView !== "complete") {
      requestAnimationFrame(() => {
        if (!$("practice").hidden) $("training-content").querySelector(".answer-report")
          ?.scrollIntoView({ block: "start" });
      });
    }
  } catch (error) {
    if (error.profile) updateTraining(error.profile, command);
    setTrainingStatus(error.message, true);
  } finally {
    setTrainingBusy(false);
  }
}

function textForm({ id, label, placeholder, submitLabel, minLength, draftKey, action }) {
  const form = element("form", "training-form");
  const title = element("label", "input-label", label);
  title.htmlFor = id;
  const input = element("textarea", "training-input");
  input.id = id;
  input.name = id;
  input.rows = 5;
  input.maxLength = 4000;
  input.minLength = minLength;
  input.placeholder = placeholder;
  input.required = true;
  input.dataset.draftKey = draftKey;
  const submit = element("button", "button primary", submitLabel);
  submit.type = "submit";
  form.append(title, input, submit);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = input.value.trim();
    if (text.length < minLength) {
      setTrainingStatus(minLength === 1 ? "Напиши ответ." : "Нужно не менее 60 символов из описания вакансии.", true);
      return;
    }
    train({ ...action, text });
  });
  return form;
}

function modeCards(modes) {
  const cards = [];
  if (modes.includes(MIXED_TRAINING)) {
    const quick = element("article", "card mode-card");
    quick.append(
      element("h2", "", "Быстрая тренировка"),
      element("p", "meta", "Пять вопросов по разным темам."),
      actionButton("Начать", "button primary", beginQuickTraining),
    );
    cards.push(quick);
  }
  const topics = modes.filter((mode) => mode !== MIXED_TRAINING && mode !== VACANCY_TRAINING);
  if (topics.length) {
    const topicCard = element("article", "card mode-card");
    const buttons = element("div", "mode-options");
    for (const topic of topics) {
      buttons.append(actionButton(topic, "button secondary", () => train({ action: "start", topic })));
    }
    topicCard.append(element("h2", "", "По теме"), buttons);
    cards.push(topicCard);
  }
  if (modes.includes(VACANCY_TRAINING)) {
    const vacancy = element("details", "card guide");
    vacancy.append(element("summary", "", "По вакансии"), textForm({
      id: "requirements",
      label: "Требования и обязанности",
      placeholder: "Вставь текст вакансии от 60 до 4000 символов",
      submitLabel: "Начать по описанию",
      minLength: 60,
      draftKey: "vacancy",
      action: { action: "start", topic: VACANCY_TRAINING },
    }));
    cards.push(vacancy);
  }
  return cards;
}

// Render a small, deliberately safe subset of Markdown. All content comes from
// textContent / text nodes, including user and model output; never inject HTML.
function appendInline(parent, text) {
  const pattern = /`([^`\n]+)`|\*\*([^*\n]+)\*\*/g;
  let offset = 0;
  for (const match of text.matchAll(pattern)) {
    parent.append(document.createTextNode(text.slice(offset, match.index)));
    parent.append(element(match[1] !== undefined ? "code" : "strong", "", match[1] ?? match[2]));
    offset = match.index + match[0].length;
  }
  parent.append(document.createTextNode(text.slice(offset)));
}

function richText(text, classname = "") {
  const root = element("div", `rich-text ${classname}`.trim());
  const lines = String(text ?? "").replace(/\r\n?/g, "\n").split("\n");
  let paragraph = [];
  let list = null;
  let code = null;
  let language = "";
  const flushParagraph = () => {
    if (!paragraph.length) return;
    const node = element("p");
    appendInline(node, paragraph.join("\n"));
    root.append(node);
    paragraph = [];
  };
  const flushCode = () => {
    const pre = element("pre", "code-block");
    pre.tabIndex = 0;
    pre.setAttribute("aria-label", language ? `Код: ${language}` : "Код");
    pre.append(element("code", "", code.join("\n")));
    root.append(pre);
    code = null;
  };
  for (const line of lines) {
    if (code !== null) {
      if (/^\s*```\s*$/.test(line)) flushCode();
      else code.push(line);
      continue;
    }
    const fence = line.match(/^\s*```([\w+-]*)\s*$/);
    if (fence) {
      flushParagraph();
      list = null;
      code = [];
      language = fence[1];
      continue;
    }
    if (!line.trim()) {
      flushParagraph();
      list = null;
      continue;
    }
    const bullet = line.match(/^\s*[•*-]\s+(.+)$/);
    const ordered = line.match(/^\s*(\d+)\.\s+(.+)$/);
    if (bullet || ordered) {
      flushParagraph();
      const tag = ordered ? "ol" : "ul";
      if (!list || list.localName !== tag) {
        list = element(tag);
        if (ordered) list.start = Number(ordered[1]);
        root.append(list);
      }
      const item = element("li");
      appendInline(item, bullet ? bullet[1] : ordered[2]);
      list.append(item);
      continue;
    }
    list = null;
    paragraph.push(line);
  }
  if (code !== null) flushCode();
  flushParagraph();
  return root;
}

function reportScore(label, value, primary = false) {
  const cell = element("div", `report-score${primary ? " report-score-primary" : ""}`);
  const result = element("strong", "report-score-value", value);
  cell.append(element("span", "meta", label), result);
  return cell;
}

function parseReport(body) {
  const lines = String(body ?? "").replace(/\r\n?/g, "\n").split("\n");
  const parts = [{ heading: "", lines: [] }];
  const marks = new Map();
  let criteria = null;
  let inCode = false;
  let section = false;
  for (const line of lines) {
    if (/^\s*```(?:[\w+-]*)\s*$/.test(line)) {
      inCode = !inCode;
      parts.at(-1).lines.push(line);
      continue;
    }
    if (!inCode) {
      const heading = line.match(/^\s*(Что получилось|Что повторить|Пример ответа):\s*(.*)$/);
      if (heading) {
        section = true;
        parts.push({ heading: heading[1], lines: heading[2] ? [heading[2]] : [] });
        continue;
      }
      // Only pull exact, numeric score/criteria lines from the introductory
      // block. Keep disputed, self-check, and unfamiliar formats as text.
      if (!section) {
        const mark = line.match(/^\s*(Оценка AI|Первая оценка|Оценка ревьюера|Итоговая оценка):\s*((?:10|[0-9])(?:[.,][0-9]+)?)\s*\/\s*10\s*$/);
        if (mark && Number(mark[2].replace(",", ".")) <= 10 && !marks.has(mark[1])) {
          marks.set(mark[1], `${mark[2]}/10`);
          continue;
        }
        const values = line.match(/^\s*Правильность:\s*([0-5])\/5\s*·\s*Полнота:\s*([0-3])\/3\s*·\s*Понятность:\s*([0-2])\/2\s*$/);
        if (values && !criteria) {
          criteria = [
            { name: "Правильность", value: Number(values[1]), max: 5 },
            { name: "Полнота", value: Number(values[2]), max: 3 },
            { name: "Понятность", value: Number(values[3]), max: 2 },
          ];
          continue;
        }
      }
    }
    parts.at(-1).lines.push(line);
  }
  return { marks, criteria, parts };
}

function structuredReport(body) {
  const root = element("div", "structured-report");
  const { marks, criteria, parts } = parseReport(body);
  if (marks.size) {
    const block = element("div", "report-scores");
    const mainLabel = marks.has("Итоговая оценка") ? "Итоговая оценка" : "Оценка AI";
    if (marks.has(mainLabel)) block.append(reportScore(mainLabel, marks.get(mainLabel), true));
    const remaining = element("div", "report-score-grid");
    for (const [label, value] of marks) {
      if (label !== mainLabel) remaining.append(reportScore(label, value));
    }
    if (remaining.childElementCount) block.append(remaining);
    root.append(block);
  }
  if (criteria) {
    const block = element("div", "report-criteria");
    for (const { name, value, max } of criteria) {
      const criterion = element("div", "report-criterion");
      const heading = element("div", "row");
      heading.append(element("span", "meta", name), element("strong", "", `${value}/${max}`));
      const progress = element("progress");
      progress.max = max;
      progress.value = value;
      progress.setAttribute("aria-label", `${name}: ${value} из ${max}`);
      criterion.append(heading, progress);
      block.append(criterion);
    }
    root.append(block);
  }
  for (const part of parts) {
    const text = part.lines.join("\n").trim();
    if (!part.heading && !text) continue;
    const content = richText(text);
    if (part.heading === "Пример ответа") {
      const details = element("details", "report-section report-example");
      details.append(element("summary", "", part.heading), content);
      root.append(details);
    } else if (part.heading) {
      const section = element("section", `report-section ${part.heading === "Что получилось" ? "report-positive" : "report-improve"}`);
      section.append(element("h3", "", part.heading), content);
      root.append(section);
    } else {
      root.append(content);
    }
  }
  return root;
}

function reportCard(report, includeQuestion = false) {
  if (!report) return notice("Разборов пока нет", "Ответь на вопрос тренировки, чтобы получить разбор.");
  const card = element("article", "card report-card answer-report");
  card.append(element("h2", "", "Разбор ответа"));
  if (includeQuestion) {
    card.append(element("p", "meta", report.topic), richText(report.question, "question-text"));
  }
  const answer = element("details", "submitted-answer");
  answer.append(element("summary", "", "Твой ответ"), element("p", "report-copy", report.answer));
  card.append(answer, structuredReport(report.body));
  if (report.can_review) {
    card.append(actionButton("Перепроверить", "button secondary", () => train({ action: "review", answer_id: report.id })));
  }
  return card;
}

function summaryCards(result, modes, active) {
  const card = element("article", "card report-card");
  const heading = element("div", "row");
  const average = element("div", "history-outcome");
  average.append(
    element("span", "meta", "Средний балл"),
    element("strong", "score training-average", score(result.average)),
  );
  heading.append(element("h2", "", "Итоги тренировки"), average);
  card.append(
    heading,
    element("p", "meta", `${result.label} · Ответы ${result.answered}/${result.total} · Оценено ${result.graded}`),
  );

  if (result.topics.length) {
    card.append(element("h3", "", "Баллы по темам"));
    for (const topic of result.topics) {
      const row = element("div", "row");
      row.append(element("span", "", topic.name), element("span", "score", score(topic.average)));
      card.append(row);
    }
  }
  if (result.losses.length) {
    card.append(element("h3", "", "Где снизили балл"));
    for (const part of result.losses) {
      card.append(element("p", "meta", `${part.name} · ${part.count} из ${result.graded} оценённых ответов`));
    }
  }
  if (result.repeated_errors.length) {
    card.append(element("h3", "", "Повторяющиеся замечания"));
    for (const error of result.repeated_errors) {
      card.append(element("p", "report-copy", `${error.text} В ${error.count} ответах.`));
    }
  }

  const cards = [card];
  const focus = result.next_topic;
  if (focus && modes.includes(focus.name) && !active) {
    const practice = element("article", "card mode-card");
    practice.append(
      element("h2", "", "Что потренировать"),
      element("p", "meta", `${focus.name} · ${score(focus.average)} в этой тренировке`),
      actionButton(`Тренировать «${focus.name}» · 10 вопросов`, "button primary", () => {
        train({ action: "start", topic: focus.name, question_count: SKILL_QUESTION_COUNT });
      }),
    );
    cards.push(practice);
  }

  const questions = element("details", "card guide");
  questions.append(element("summary", "", "Разбор по вопросам"));
  const list = element("div", "stack result-questions");
  for (const question of result.questions) {
    const row = element("details", "submitted-answer");
    const mark = question.state === "scored" ? score(question.score)
      : question.state === "self_check" ? "Самопроверка" : "Спорная оценка";
    row.append(
      element("summary", "", `Вопрос ${question.position + 1} · ${question.topic} · ${mark}`),
      richText(question.prompt),
    );
    if (question.criteria.length) {
      const parts = question.criteria.map((part) => `${part.name} ${part.score}/${part.max}`);
      row.append(element("p", "meta", parts.join(" · ")));
    }
    for (const error of question.errors) row.append(element("p", "report-copy", error));
    list.append(row);
  }
  questions.append(list);
  cards.push(questions);
  return cards;
}

function renderTraining() {
  const root = $("training-content");
  const { active, modes, report, summary } = profile.training;
  if (trainingView === "report") {
    root.replaceChildren(reportCard(report, true), actionButton(
      active ? "К тренировке" : "Выбрать тренировку", "button primary", () => viewTraining(),
    ));
    return;
  }
  if (trainingView === "complete") {
    const cards = summary ? summaryCards(summary, modes, active)
      : [notice("Тренировка завершена", "Результат сохранён в истории и прогрессе.")];
    if (report && (!summary || summary.questions.at(-1)?.id === report.id)) {
      const last = element("details", "card guide");
      last.id = "summary-last-review";
      last.append(element("summary", "", "Последний разбор"), reportCard(report, true));
      cards.push(last);
    }
    const actions = element("div", "training-actions");
    actions.append(
      actionButton(active ? "К активной тренировке" : "Новая тренировка", "button secondary", () => viewTraining()),
      actionButton("Мой прогресс", "button secondary", () => showPage("skills")),
    );
    root.replaceChildren(...cards, actions);
    return;
  }
  if (!active) {
    root.replaceChildren(...modeCards(modes));
    return;
  }

  const task = element("article", "card task-card");
  const heading = element("div", "task-heading");
  const questionNumber = `Вопрос ${active.position + 1} из ${active.total}`;
  heading.append(element("span", "status", questionNumber), element("span", "meta", active.topic));
  const progress = element("progress", "question-progress");
  progress.max = active.total;
  progress.value = active.position + Number(active.awaiting_next);
  progress.setAttribute("aria-label", "Отвечено вопросов");
  task.append(heading, progress, richText(active.prompt, "question-text"));
  const current = { session_id: active.id, position: active.position };
  const actions = element("div", "training-actions");
  if (active.awaiting_next) {
    actions.append(actionButton("Следующий вопрос", "button primary", () => train({ ...current, action: "next" })));
  } else {
    task.append(textForm({
      id: "interview-answer",
      label: "Твой ответ",
      placeholder: "Напиши ответ",
      submitLabel: "Отправить ответ",
      minLength: 1,
      draftKey: `${active.id}:${active.position}`,
      action: { ...current, action: "answer" },
    }));
  }
  actions.append(actionButton("Остановить тренировку", "button secondary", () => train({ ...current, action: "cancel" })));
  root.replaceChildren(task);
  if (active.awaiting_next) root.append(reportCard(report));
  root.append(actions);
}

const demoPrompts = {
  SQL: [
    "Есть таблица orders с полями user_id и order_id. Как посчитать число заказов по каждому пользователю?",
    "Как найти пользователей, у которых за последние 30 дней было больше трёх заказов?",
    "Чем LEFT JOIN отличается от INNER JOIN? Приведи пример, когда результат будет разным.",
    "В таблице users есть id, а в orders — id и user_id. Как найти пользователей без заказов?",
    "Как найти товары с одинаковыми SKU в таблице products(id, sku)? Выведи SKU и число записей.",
    "В orders есть user_id и created_at. Как найти дату первого заказа каждого пользователя?",
    "Как найти пользователей хотя бы с одним оплаченным заказом? Поле статуса называется status.",
    "Как посчитать сумму только оплаченных заказов каждого пользователя в orders(user_id, amount, status)?",
    "Как найти ежедневное число заказов из таблицы orders(id, created_at) в PostgreSQL?",
    "Как вывести по три самых дорогих заказа каждого пользователя из orders(id, user_id, amount)?",
  ],
  "Статистика": [
    "Когда медиана лучше среднего описывает типичное значение? Приведи пример.",
    "Почему увеличение выборки снижает неопределённость оценки? Объясни своими словами.",
    "Что показывает доверительный интервал и от чего зависит его ширина?",
    "В выборке есть несколько очень больших значений. Как проверить, насколько они влияют на вывод?",
    "Почему корреляции между временем в приложении и покупками недостаточно для вывода о причине?",
    "Как изменится медиана и среднее ряда 5, 6, 8, 9, 10, если заменить 10 на 100?",
    "В каких случаях средневзвешенная величина даёт другой результат, чем простое среднее?",
    "Чем ошибка первого рода отличается от ошибки второго рода на примере проверки гипотезы?",
    "Когда выборку из пользователей онлайн-сервиса можно считать репрезентативной?",
    "Что больше влияет на ширину доверительного интервала средней величины: разброс данных или размер выборки?",
  ],
  "A/B-тесты": [
    "В группе A 100 покупок из 2000, в B — 120 из 2000. Как сравнить конверсии?",
    "Какие метрики проверишь перед решением о запуске новой версии продукта?",
    "Почему анализ теста сразу после выхода на значимость может привести к ошибке?",
    "В A и B ожидали по 50% пользователей, но получили 40% и 60%. Что проверишь перед расчётом эффекта?",
    "Конверсия выросла, а число возвратов увеличилось. Какие данные нужны, чтобы принять решение о запуске?",
    "Как выбрать единицу рандомизации для теста новой функции совместного доступа?",
    "Что произойдёт с результатом теста, если у одного пользователя может быть несколько устройств?",
    "Как выбрать основную метрику для эксперимента с новым шагом оплаты?",
    "Оценка эффекта близка к нулю, но интервал широкий. Какие выводы можно сделать?",
    "Как бы ты определил минимальный эффект, который имеет смысл искать в эксперименте?",
  ],
  "Продуктовые метрики": [
    "Как посчитать D1 retention для когорты из 200 пользователей?",
    "Конверсия в покупку снизилась. Как выяснить, на каком шаге воронки возникла проблема?",
    "Какую метрику выберешь для оценки новой функции рекомендаций и почему?",
    "DAU вырос, а удержание новых пользователей снизилось. Как проверишь, какие группы дали этот эффект?",
    "Как сравнить конверсию двух каналов привлечения, если их пользователи отличаются по устройствам?",
    "Как посчитать конверсию из просмотра карточки товара в покупку за неделю?",
    "Чем DAU отличается от числа сессий? Как обе метрики изменятся, если пользователи стали заходить чаще?",
    "С чего начать анализ роста выручки в приложении за месяц?",
    "Почему средний доход на пользователя может упасть при росте среднего чека?",
    "Как выбрать период наблюдения для оценки удержания пользователей подписки?",
  ],
};

function demoQuestion(session) {
  const topics = Object.keys(demoPrompts);
  const topic = demoPrompts[session.label] ? session.label : topics[session.position % topics.length];
  return { ...session, topic, prompt: demoPrompts[topic][session.position] };
}

function demoTrainingSummary(session, lastAnswerId) {
  const counts = new Map();
  const questions = Array.from({ length: session.total }, (_, position) => {
    const { topic, prompt } = demoQuestion({ ...session, position });
    counts.set(topic, (counts.get(topic) ?? 0) + 1);
    return {
      id: lastAnswerId - session.total + position + 1, position, topic, prompt,
      state: "scored", score: 8, errors: [],
      criteria: [
        { name: "Правильность", score: 5, max: 5 },
        { name: "Полнота", score: 1, max: 3 },
        { name: "Понятность", score: 2, max: 2 },
      ],
    };
  });
  return {
    id: session.id, label: session.label, total: session.total, answered: session.total,
    graded: session.total, average: 8, questions,
    topics: Array.from(counts, ([name, count]) => ({ name, count, average: 8 })),
    losses: [{ name: "Полнота", count: session.total }], repeated_errors: [], next_topic: null,
  };
}

function applyDemoTraining(command) {
  const updated = structuredClone(profile);
  const state = updated.training;
  const latest = updated.history[0];
  switch (command.action) {
    case "start":
    case "start_vacancy": {
      if (state.active) throw new Error("У тебя уже есть активная тренировка.");
      const label = command.action === "start_vacancy" ? VACANCY_TRAINING : command.topic;
      const id = (latest?.id ?? 0) + 1;
      const total = command.question_count ?? SHORT_QUESTION_COUNT;
      state.active = demoQuestion({ id, label, position: 0, total, awaiting_next: false });
      updated.history.unshift({
        id, label, status: "active", answered: 0, total, average: null,
        created_at: new Date().toISOString().slice(0, 19).replace("T", " "),
      });
      updated.history = updated.history.slice(0, 5);
      break;
    }
    case "answer": {
      const question = state.active;
      state.report = {
        id: updated.answers + 1, topic: question.topic, question: question.prompt,
        answer: command.text, can_review: true,
        body: "Оценка AI: 8/10\nПравильность: 5/5 · Полнота: 1/3 · Понятность: 2/2\n\nЭто демонстрационный разбор, а не реальная оценка ответа.\n\nЧто получилось:\n• Показан пример обратной связи.\n\nЧто повторить:\nПроверь граничные случаи.\n\nПример ответа:\nДемонстрационный пример SQL:\n```sql\nSELECT user_id, COUNT(*)\nFROM orders\nGROUP BY user_id;\n```",
      };
      latest.answered += 1;
      latest.average = 8;
      updated.answers += 1;
      if (latest.answered === question.total) {
        latest.status = "completed";
        updated.completed += 1;
        state.summary = demoTrainingSummary(question, state.report.id);
        state.active = null;
      } else {
        question.awaiting_next = true;
      }
      break;
    }
    case "next":
      state.active = demoQuestion({ ...state.active, position: state.active.position + 1, awaiting_next: false });
      break;
    case "cancel":
      latest.status = "cancelled";
      state.active = null;
      break;
    case "review":
      state.report.can_review = false;
      state.report.body = state.report.body.replace(
        "Оценка AI: 8/10",
        "Первая оценка: 8/10\nОценка ревьюера: 8/10\nИтоговая оценка: 8/10"
      );
      break;
  }
  return updated;
}
