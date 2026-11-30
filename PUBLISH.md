# Публикация DeezLoadAgent на GitHub

Локальный git-репозиторий уже создан и содержит первый коммит
`feat: initial DeezLoadAgent CLI implementation`. Осталось опубликовать его как
**публичный** репозиторий на GitHub.

> ⚠️ **Безопасность.** Никогда не коммитьте и не публикуйте секреты, токены и
> файлы `.env`. `.gitignore` уже исключает `.venv/`, `.env`, `__pycache__/`,
> `.deez_cache.json` и результаты (`results.*`). Перед публикацией проверьте
> `git status` и `git diff --staged`.

---

## Вариант A — через GitHub CLI (`gh`)

### 1. Установить `gh`

Windows (winget):

```powershell
winget install --id GitHub.cli
```

macOS (Homebrew):

```bash
brew install gh
```

Linux (Debian/Ubuntu):

```bash
sudo apt install gh
```

После установки перезапустите терминал, чтобы `gh` попал в `PATH`.

### 2. Авторизоваться

```bash
gh auth login
```

Выберите `GitHub.com` → `HTTPS` → `Login with a web browser` и следуйте
инструкциям (либо используйте персональный токен с правами `repo`).

Проверка статуса:

```bash
gh auth status
```

### 3. Создать публичный репозиторий и запушить

```bash
cd DeezLoadAgent

gh repo create DeezLoadAgent --public --source=. --remote=origin --push \
  --description "CLI tool: get Deezer share links for a list of tracks (Song - Artist)"
```

Команда создаёт репозиторий `<USER>/DeezLoadAgent`, добавляет remote `origin`
и выполняет push текущей ветки.

### 4. Проверить результат

```bash
gh repo view --web
```

Убедитесь, что репозиторий отображается как **Public**.

---

## Вариант B — без `gh` (только git)

### 1. Создать пустой репозиторий на GitHub

Через веб-интерфейс: <https://github.com/new> → имя `DeezLoadAgent` →
visibility **Public** → **Create repository** (без README/.gitignore/LICENSE,
чтобы не было конфликта с локальной историей).

### 2. Добавить remote и запушить

```bash
cd DeezLoadAgent

git remote add origin https://github.com/<USER>/DeezLoadAgent.git
git branch -M main
git push -u origin main
```

Замените `<USER>` на ваш GitHub-логин.

> Если push запрашивает пароль — используйте **Personal Access Token** вместо
> пароля (Settings → Developer settings → Personal access tokens), или настройте
> SSH: `git remote set-url origin git@github.com:<USER>/DeezLoadAgent.git`.

---

## Проверка visibility (репозиторий должен быть публичным)

- Откройте `https://github.com/<USER>/DeezLoadAgent` в режиме инкогнито — страница
  должна открываться без авторизации.
- Либо в настройках: **Settings → General → Danger Zone** — там будет пункт
  `Change visibility`, и текущее состояние — **Public**.
- Через `gh`:

  ```bash
  gh repo view <USER>/DeezLoadAgent --json visibility,url
  ```

  Ожидается `"visibility": "PUBLIC"`.

---

## Чек-лист перед публикацией

- [ ] `git status` — нет незакоммиченных секретов/артефактов.
- [ ] `.gitignore` исключает `.venv/`, `.env`, `__pycache__/`, `.deez_cache.json`, `results.*`.
- [ ] `python -m pytest tests -q` — все тесты проходят (212 passed).
- [ ] `README.md` актуален.
- [ ] Репозиторий создан как **Public**, push выполнен, ссылка открывается
      в режиме инкогнито.
