const $ = (id) => document.getElementById(id);
const tg = window.Telegram?.WebApp;
const demo = ["localhost", "127.0.0.1"].includes(location.hostname)
  && new URLSearchParams(location.search).get("demo") === "1";
const stateNames = {
  confirmed: "Подтверждён",
  practice: "Стоит подтянуть",
  unmeasured: "Мало данных",
};
const priorities = {
  required: "Обязательные навыки",
  preferred: "Будет плюсом",
  unspecified: "Обязательность не указана",
};
const statusNames = { active: "В процессе", completed: "Завершена", cancelled: "Остановлена" };
const topics = [
  { name: "SQL", count: 5, average: 8.8, state: "confirmed" },
  { name: "Статистика", count: 3, average: 6.7, state: "practice" },
  { name: "A/B-тесты", count: 1, average: 8, state: "unmeasured" },
  { name: "Продуктовые метрики", count: 0, average: null, state: "unmeasured" },
];
const demoProfile = {
  name: "Анна", bot: "AnalystMockBot", completed: 3, answers: 9, average: 8,
  role: "product_analyst", roles: [{ id: "product_analyst", label: "Product Analyst" }],
  topics, vacancies_enabled: true, focus: "Статистика", uncertain: 0, flagged: 0,
  training: {
    active: null, report: null, summary: null,
    modes: [...topics.map((topic) => topic.name), MIXED_TRAINING, VACANCY_TRAINING],
  },
  history: [
    { id: 3, label: "SQL", created_at: "2026-11-28 12:00:00", status: "completed", answered: 3, average: 9 },
    { id: 2, label: "Статистика", created_at: "2026-11-26 14:00:00", status: "completed", answered: 3, average: 6.7 },
    { id: 1, label: "Смешанная тренировка", created_at: "2026-11-23 10:00:00", status: "completed", answered: 3, average: 8.3 },
  ],
};
const demoJobs = [
  { id: "100", title: "Junior Product Analyst", employer: "Пример компании", city: "Москва",
    matches: [{ ...topics[0], priority: "required" }, { ...topics[2], priority: "preferred" }] },
  { id: "200", title: "Продуктовый аналитик", employer: "Пример команды", city: "Удалённо",
    matches: [{ ...topics[1], priority: "required" }, { ...topics[3], priority: "required" }] },
];
let profile;
let currentScope;
let jobsRequest;
let jobsOpened = false;
const number = new Intl.NumberFormat("ru", { maximumFractionDigits: 1 });
const score = (value) => value == null ? "—" : `${number.format(value)}/10`;

function element(tag, classname, label) {
  const node = document.createElement(tag);
  if (classname) node.className = classname;
  if (label != null) node.textContent = label;
  return node;
}

function notice(title, detail) {
  const node = element("div", "card notice");
  node.append(element("h3", "", title), element("p", "", detail));
  return node;
}

function renderProfile() {
  const directions = profile.roles;
  const selector = $("direction");
  selector.replaceChildren(...directions.map(({ id, label }) => {
    const option = element("option", "", label);
    option.value = id;
    return option;
  }));
  selector.value = profile.role;
  selector.disabled = trainingBusy || Boolean(profile.training.active);
  $("direction-control").hidden = directions.length < 2;
  $("single-direction").hidden = directions.length > 1;
  $("single-direction").textContent = directions.find(({ id }) => id === profile.role)?.label || "";
  $("greeting").textContent = profile.name ? `Привет, ${profile.name}!` : "Твой прогресс";
  $("completed").textContent = number.format(profile.completed);
  $("answers").textContent = number.format(profile.answers);
  $("average").textContent = score(profile.average);
  $("training").textContent = profile.training.active ? "Продолжить тренировку" : "Начать тренировку";
  $("last-review").hidden = !profile.training.report;
  $("telegram-id").hidden = !profile.telegram_id;
  $("telegram-id").textContent = profile.telegram_id ? `Твой Telegram ID: ${profile.telegram_id}` : "";
  $("processing-info").textContent = demo
    ? "В деморежиме используются примеры."
    : profile.provider === "openai"
      ? "Ответы отправляются в OpenAI для разбора. Не добавляй пароли и конфиденциальные данные."
      : "Ответы обрабатывает Ollama. Не добавляй пароли и конфиденциальные данные.";

  const history = profile.history.map((session) => {
    const row = element("article", "card history-card");
    const symbol = element("div", "history-symbol");
    symbol.setAttribute("aria-hidden", "true");
    symbol.append(element("span", "icon icon-history"));
    const info = element("div");
    const day = new Date(`${session.created_at.replace(" ", "T")}Z`);
    const date = Number.isNaN(day.getTime()) ? "" : day.toLocaleDateString("ru", { day: "numeric", month: "short" });
    const total = session.total ?? 3;
    const summary = [date, statusNames[session.status], `Ответы ${session.answered}/${total}`];
    info.append(element("h3", "", session.label), element("p", "meta", summary.filter(Boolean).join(" · ")));
    const outcome = element("div", "history-outcome");
    outcome.append(element("span", "score", score(session.average)));
    if (profile.training.summary?.id === session.id) {
      outcome.append(actionButton("Итоги", "text-button", () => viewTraining("complete")));
    }
    row.append(symbol, info, outcome);
    return row;
  });
  $("history").replaceChildren(...(history.length ? history : [
    notice("История пока пуста", "Здесь появятся результаты первых тренировок."),
  ]));

  $("skill-lock-note").hidden = !profile.training.active;
  $("skill-cards").replaceChildren(...profile.topics.map((topic) => {
    const card = element("article", "card skill-card");
    const heading = element("div", "row");
    heading.append(element("h3", "", topic.name), element("span", "score", score(topic.average)));
    const bar = element("progress");
    bar.max = 10;
    bar.value = topic.average ?? 0;
    bar.setAttribute("aria-label", `${topic.name}: ${score(topic.average)}`);
    const footer = element("div", "skill-footer");
    footer.append(
      element("span", `status ${topic.state}`, stateNames[topic.state]),
      element("span", "meta", `Ответов: ${number.format(topic.count)}`),
    );
    card.append(heading, bar, footer);
    if (profile.training.modes.includes(topic.name)) {
      const practice = actionButton("Тренировать · 10 вопросов", "button secondary skill-practice", () => {
        train({ action: "start", topic: topic.name, question_count: SKILL_QUESTION_COUNT });
      });
      practice.setAttribute("aria-label", `Тренировать «${topic.name}», 10 вопросов`);
      practice.disabled = trainingBusy || Boolean(profile.training.active);
      card.append(practice);
    }
    return card;
  }));
  const details = $("progress-details");
  details.replaceChildren();
  if (profile.focus) {
    details.append(notice("Что повторить", `Самый низкий средний балл сейчас по теме «${profile.focus}».`));
  }
  if (profile.trend) {
    details.append(notice("Динамика оценок",
      `Последние 5 ответов — ${score(profile.trend.last)}. Предыдущие 5 — ${score(profile.trend.prior)}.`));
  }
  if (profile.uncertain || profile.flagged) {
    details.append(notice("Вне среднего балла",
      `Без автоматической оценки — ${profile.uncertain}. Спорных оценок — ${profile.flagged}.`));
  }
}

async function api(path, { signal, command } = {}) {
  const request = { method: "POST", body: tg.initData, cache: "no-store", signal };
  if (command) {
    request.headers = { "Content-Type": "application/json" };
    request.body = JSON.stringify({ ...command, init_data: tg.initData });
  }
  const response = await fetch(`api/${path}`, request);
  if (response.status === 401) throw new Error("Закрой и снова открой приложение в Telegram.");
  if (response.status === 403) throw new Error("Этот аккаунт пока не получил доступ к боту.");
  if (!response.ok) {
    const details = await response.json().catch(() => null);
    const error = new Error(details?.error || "Сервер временно недоступен.");
    error.profile = details?.profile;
    throw error;
  }
  return response.json();
}

async function changeDirection() {
  const selector = $("direction");
  const role = selector.value;
  if (trainingBusy || role === profile.role || profile.training.active) {
    selector.value = profile.role;
    return;
  }
  const status = $("direction-status");
  status.hidden = false;
  status.classList.remove("training-error");
  status.textContent = "Сохраняю направление…";
  const command = { action: "select_role", role };
  setTrainingBusy(true);
  try {
    updateTraining((await api("training", { command })).profile, command);
    status.hidden = true;
  } catch (error) {
    if (error.profile) updateTraining(error.profile, command);
    selector.value = profile.role;
    status.textContent = error.message;
    status.classList.add("training-error");
  } finally {
    setTrainingBusy(false);
  }
}

function jobCard(job) {
  const card = element("article", "card job");
  card.append(element("h3", "", job.title), element("p", "meta", [job.employer, job.city].filter(Boolean).join(" · ")));
  for (const [priority, label] of Object.entries(priorities)) {
    const matches = job.matches.filter((match) => match.priority === priority);
    if (!matches.length) continue;
    const group = element("div", "job-group");
    group.append(element("strong", "group-title", label));
    for (const match of matches) {
      const row = element("div", "row");
      const detail = match.state === "unmeasured"
        ? `Мало данных (${match.count}/3)`
        : `${stateNames[match.state]} · ${score(match.average)}`;
      row.append(element("b", "", match.name), element("span", `status ${match.state}`, detail));
      group.append(row);
    }
    card.append(group);
  }
  if (!job.matches.length) card.append(element("p", "meta", "Открой описание вакансии, чтобы сверить требования."));
  const actions = element("div", "job-actions");
  if (!demo) {
    const view = element("a", "button secondary", "Смотреть на hh.ru");
    view.href = `https://hh.ru/vacancy/${encodeURIComponent(job.id)}`;
    view.target = "_blank";
    view.rel = "noopener noreferrer";
    if (tg?.openLink) view.addEventListener("click", (event) => {
      event.preventDefault();
      tg.openLink(view.href);
    });
    actions.append(view);
  }
  if (profile.training.modes.includes(VACANCY_TRAINING)) {
    actions.append(actionButton("Тренировка по вакансии", "button primary", () => {
      train({ action: "start_vacancy", vacancy_id: job.id });
    }));
  }
  if (actions.childElementCount) card.append(actions);
  return card;
}

async function loadJobs(scope) {
  jobsRequest?.abort();
  currentScope = scope;
  const jobs = $("jobs");
  $("filters").hidden = !profile.vacancies_enabled;
  if (!profile.vacancies_enabled) {
    jobs.replaceChildren(notice("Подбор пока недоступен", "Вакансии появятся после подключения hh.ru."));
    return;
  }
  for (const button of $("filters").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.scope === scope));
  }
  const controller = new AbortController();
  jobsRequest = controller;
  jobs.replaceChildren(notice("Ищем вакансии", "Сверяем требования с твоими результатами…"));
  try {
    const locationName = { moscow: "Москва", remote: "Удалённо" }[scope];
    const filters = new URLSearchParams({ scope, role: profile.role });
    const items = demo
      ? demoJobs.filter((job) => !locationName || job.city === locationName)
      : (await api(`vacancies?${filters}`, { signal: controller.signal })).items;
    if (controller.signal.aborted) return;
    jobs.replaceChildren(...(items.length
      ? items.map(jobCard)
      : [notice("Свежих вакансий нет", "Попробуй поискать с другим фильтром.")]));
  } catch (error) {
    if (controller.signal.aborted) return;
    if (error.profile && error.profile.role !== profile.role) {
      updateTraining(error.profile, { action: "refresh" });
      return;
    }
    const card = notice("Не получилось загрузить вакансии", error.message);
    const retry = element("button", "button primary", "Повторить");
    retry.addEventListener("click", () => loadJobs(currentScope));
    card.append(retry);
    jobs.replaceChildren(card);
  }
}

function showPage(page) {
  for (const tab of document.querySelectorAll("[data-page]")) {
    const selected = tab.dataset.page === page;
    $(tab.dataset.page).hidden = !selected;
    if (selected) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  $("page-scroll").scrollTop = 0;
  if (page === "vacancies" && !jobsOpened) {
    jobsOpened = true;
    loadJobs(currentScope || "all");
  }
}

for (const button of document.querySelectorAll("[data-page]")) {
  button.addEventListener("click", () => {
    if (button.dataset.page === "practice") viewTraining();
    else showPage(button.dataset.page);
  });
}
for (const button of document.querySelectorAll("[data-scope]")) {
  button.addEventListener("click", () => loadJobs(button.dataset.scope));
}

function theme() {
  const dark = tg?.initData ? tg.colorScheme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  if (tg?.initData && tg.isVersionAtLeast("6.9")) {
    const color = dark ? "#111713" : "#f2f5ed";
    tg.setHeaderColor(color);
    tg.setBackgroundColor(color);
  }
}

async function start() {
  $("retry").hidden = true;
  if (!tg?.initData && !demo) {
    $("gate-title").textContent = "Открой в Telegram";
    $("gate-text").textContent = "Зайди в чат с ботом и открой приложение через меню.";
    $("gate-link").hidden = false;
    return;
  }
  $("gate-title").textContent = "Открываем кабинет";
  $("gate-text").textContent = "Загружаем результаты тренировок…";
  try {
    profile = demo ? demoProfile : await api("overview");
    renderProfile();
    renderTraining();
    $("demo-note").hidden = !demo;
    $("gate").hidden = true;
    $("app").hidden = false;
    $("navigation").hidden = false;
  } catch (error) {
    $("gate-title").textContent = "Кабинет недоступен";
    $("gate-text").textContent = error.message;
    $("retry").hidden = false;
  }
}

$("retry").addEventListener("click", start);
$("direction").addEventListener("change", changeDirection);
$("training").addEventListener("click", beginQuickTraining);
$("last-review").addEventListener("click", () => viewTraining("report"));
theme();
tg?.onEvent("themeChanged", theme);
tg?.ready();
tg?.expand();
start();
