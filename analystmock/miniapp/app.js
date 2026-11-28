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
  topics, vacancies_enabled: true,
  history: [
    { label: "SQL", created_at: "2026-11-28 12:00:00", status: "completed", answered: 3, average: 9 },
    { label: "Статистика", created_at: "2026-11-26 14:00:00", status: "completed", answered: 3, average: 6.7 },
    { label: "Смешанная тренировка", created_at: "2026-11-23 10:00:00", status: "completed", answered: 3, average: 8.3 },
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

function chatLink(link, payload) {
  link.href = `https://t.me/${profile.bot}${!demo && payload ? `?start=${payload}` : ""}`;
  if (!tg?.initData) return;
  link.addEventListener("click", (event) => {
    event.preventDefault();
    tg.openTelegramLink(link.href);
  });
}

function renderProfile() {
  $("greeting").textContent = profile.name ? `Привет, ${profile.name}!` : "Твой прогресс";
  $("avatar").textContent = Array.from(profile.name.trim())[0]?.toLocaleUpperCase("ru") || "AM";
  $("completed").textContent = number.format(profile.completed);
  $("answers").textContent = number.format(profile.answers);
  $("average").textContent = score(profile.average);
  const training = $("training");
  const active = profile.history.some((session) => session.status === "active");
  training.textContent = active ? "Продолжить тренировку" : "Начать тренировку";
  chatLink(training, "train");

  const history = profile.history.map((session) => {
    const row = element("article", "card history-card");
    const symbol = element("div", "history-symbol");
    symbol.setAttribute("aria-hidden", "true");
    symbol.append(element("span", "icon icon-history"));
    const info = element("div");
    const day = new Date(`${session.created_at.replace(" ", "T")}Z`);
    const date = Number.isNaN(day.getTime()) ? "" : day.toLocaleDateString("ru", { day: "numeric", month: "short" });
    const summary = [date, statusNames[session.status]];
    if (session.status !== "completed") summary.push(`Ответы ${session.answered}/3`);
    info.append(element("h3", "", session.label), element("p", "meta", summary.filter(Boolean).join(" · ")));
    row.append(symbol, info, element("span", "score", score(session.average)));
    return row;
  });
  $("history").replaceChildren(...(history.length ? history : [
    notice("История пока пуста", "Здесь появятся результаты первых тренировок."),
  ]));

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
    return card;
  }));
}

async function api(path, signal) {
  const response = await fetch(`api/${path}`, { method: "POST", body: tg.initData, cache: "no-store", signal });
  if (response.status === 401) throw new Error("Закрой и снова открой приложение в Telegram.");
  if (response.status === 403) throw new Error("Этот аккаунт пока не получил доступ к боту.");
  if (!response.ok) {
    const details = await response.json().catch(() => null);
    throw new Error(details?.error || "Сервер временно недоступен.");
  }
  return response.json();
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
  if (!demo) {
    const actions = element("div", "job-actions");
    const view = element("a", "button secondary", "Смотреть на hh.ru");
    view.href = `https://hh.ru/vacancy/${encodeURIComponent(job.id)}`;
    view.target = "_blank";
    view.rel = "noopener noreferrer";
    if (tg?.openLink) view.addEventListener("click", (event) => {
      event.preventDefault();
      tg.openLink(view.href);
    });
    const practice = element("a", "button primary", "Тренировка");
    chatLink(practice, `job_${encodeURIComponent(job.id)}`);
    actions.append(view, practice);
    card.append(actions);
  }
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
    const items = demo
      ? demoJobs.filter((job) => !locationName || job.city === locationName)
      : (await api(`vacancies?scope=${encodeURIComponent(scope)}`, controller.signal)).items;
    if (controller.signal.aborted) return;
    jobs.replaceChildren(...(items.length
      ? items.map(jobCard)
      : [notice("Свежих вакансий нет", "Попробуй поискать с другим фильтром.")]));
  } catch (error) {
    if (controller.signal.aborted) return;
    const card = notice("Не получилось загрузить вакансии", error.message);
    const retry = element("button", "button primary", "Повторить");
    retry.addEventListener("click", () => loadJobs(currentScope));
    card.append(retry);
    jobs.replaceChildren(card);
  }
}

for (const button of document.querySelectorAll("[data-page]")) {
  button.addEventListener("click", () => {
    for (const tab of document.querySelectorAll("[data-page]")) {
      const selected = tab === button;
      $(tab.dataset.page).hidden = !selected;
      if (selected) tab.setAttribute("aria-current", "page");
      else tab.removeAttribute("aria-current");
    }
    window.scrollTo(0, 0);
    if (button.dataset.page === "vacancies" && !jobsOpened) {
      jobsOpened = true;
      loadJobs("all");
    }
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
    $("demo-note").hidden = !demo;
    $("gate").hidden = true;
    $("app").hidden = false;
  } catch (error) {
    $("gate-title").textContent = "Кабинет недоступен";
    $("gate-text").textContent = error.message;
    $("retry").hidden = false;
  }
}

$("retry").addEventListener("click", start);
theme();
tg?.onEvent("themeChanged", theme);
tg?.ready();
tg?.expand();
start();
