# CampusMate 云端账号配置指南（新手向）

这份指南帮你做到一件件事：**云端的数据不再因为重新部署而清空**。

原理很简单：你的数据会存进一个**只有你能看到的 GitHub 私有仓库**。云端网页启动时会把数据读出来，你每次修改后会自动写回去。账号密码不是明文保存，而是加盐哈希（相当于不可逆的指纹）。

---

## 一、先搞清楚三件事

1. **本地和云端是两套独立的数据。** 本地打开网页还是老样子、不用登录；云端才需要注册账号。
2. **不要把你现有的公开代码仓库当数据仓库。** CampusMate 的代码仓库是公开的，数据放进去等于公开你的任务和对话。必须单独建一个**私有**仓库。
3. **需要一次性配置。** 大约 10 分钟，之后就不用管了。

---

## 二、建一个私有数据仓库

1. 打开 GitHub，点右上角的 **`+`** → **New repository**。
2. Repository name 填：`campusmate-data`
3. 选中 **Private**（这一步非常重要，千万别选 Public）。
4. 勾选 **Add a README file**，然后点 **Create repository**。
5. 记一下地址栏里的仓库地址，形如 `https://github.com/你的用户名/campusmate-data`。

---

## 三、生成一个访问令牌（PAT）

这个令牌就是云端网页读写你那个私有仓库的钥匙。

1. 点右上角头像 → **Settings** → **Developer settings** → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**。
2. 按下面填：
   - **Token name**：`campusmate-streamlit`
   - **Expiration**：选 90 天（到期后重新生成一个，更新一下云端的 secrets 即可）
   - **Repository access**：选 **Only select repositories**，然后勾选刚才建的 `campusmate-data`
   - **Permissions** → **Repository permissions** → 找到 **Contents**，改成 **Read and write**
3. 点 **Generate token**。
4. **立刻复制那串令牌**（页面只显示这一次，关掉就再也看不到了）。

> 令牌相当于密码，别发在聊天里、别截图、别提交到 Git。如果不小心泄露，去 GitHub 把这个令牌撤销再生成一个新的。

---

## 四、把令牌填到 Streamlit Cloud

> **先看这一条，很多人卡在这里**：Secrets **不在**应用运行页面的 `···` 菜单里。
> 那个菜单永远只有 Rerun / Clear cache / Print / Record screen 四项——它是给访客用的，
> 不是管理入口。真正填 Secrets 的地方在你的**部署后台**，路径见下面第 1 步。

1. 打开 **<https://share.streamlit.io>** ，点 **Continue with GitHub**，用你推送代码的那个 GitHub 账号登录。
2. 登录后会进入 **Workspace**（应用列表），找到 CampusMate 那一张应用卡片。
3. 点卡片右上角的 **`⋮`**（三个竖点）→ **Settings**。
4. 在弹出的窗口顶部选 **Secrets** 标签页。
5. 把下面这段粘进去（`token` 和仓库名换成你自己的）：

```toml
CAMPUSMATE_GITHUB_TOKEN = "github_pat_你刚复制的令牌"
CAMPUSMATE_DATA_REPO = "你的用户名/campusmate-data"
CAMPUSMATE_DATA_BRANCH = "main"
```

6. 点 **Save**。应用会自动重启。
7. 刷新应用网页，这时应该看到「登录 CampusMate」页面，说明配置成功了。

> **备选路径**：如果你已经在 share.streamlit.io 登录了，直接打开应用页面，右上角 `···`
> 里会多出 **Settings** 一项，点它也能进到同一个设置窗口。看不到 Settings 就是这个原因——
> 浏览器当前没有登录成 App 的所有者。

> 本地运行不需要任何配置：没有这些 secret 时，本地网页跟以前完全一样，直接就能用。

---

## 五、注册账号并导入现有数据

1. 在云端网页点 **注册**，填用户名和密码（用户名 3–32 位，密码至少 8 位）。
2. 注册完会看到「云端数据目前是空的」提示。
3. 如果你之前在本地用了 CampusMate（有任务、课程、对话记录），这样把它们弄上来：
   - 本地打开 CampusMate → **数据管理** → **下载数据压缩包（.zip）**
   - 回到云端网页 → 在首次引导里上传这个 zip → 点「导入到我的云端账号」
   - 稍等几秒，数据就同步到你的私有仓库了。
4. 如果暂时不想导入，点「暂时跳过，开始使用」，以后也可以在「数据管理」页随时导入。

---

## 六、日常使用与验证

- **每次修改会自动同步**：加任务、改课程、聊天、记录学习时间，页面右上角会提示「已同步到云端」。
- **验证是否真的保住了**：改一条数据后，去 GitHub 打开 `campusmate-data` 仓库 → `users` 目录，应该能看到一个json 文件。或者直接在 Streamlit Cloud 点 **Reboot app**，重启后重新登录，数据还在就说明成功了。
- **手动同步**：「数据管理」页有「立即同步到云端」按钮。
- **退出登录**：左侧边栏底部「退出登录」。退出前会把未同步的修改写回云端。

---

## 七、常见问题

**Q：应用页面的 `···` 菜单里没有 Settings，找不到 Secrets 在哪？**
A：Secrets 只在部署后台里，不在应用页面。打开 <https://share.streamlit.io> 用 GitHub 登录 → Workspace → 找到应用卡片 → 卡片右上角 `⋮` → Settings → Secrets。应用页面的 `···` 只有访客菜单（Rerun / Clear cache / Print / Record screen）。

**Q：登录 share.streamlit.io 后 Workspace 里看不到我的应用？**
A：说明当前登录的 GitHub 账号不是当初部署应用的那个。点右上角头像退出，换用部署时那个账号登录。如果你当初就是用 `KikiCai-Justin` 这个账号部署的，就必须用它登录。

**Q：提示「其他设备已更新云端数据，本次修改未保存」怎么办？**
A：说明你在另一台设备改过数据，当前页面版本旧了。刷新页面重新登录即可，不会丢任何一边的数据。

**Q：提示「同步失败」怎么办？**
A：先看网络是否正常。如果多次失败，去 GitHub 检查那个令牌是否过期或被撤销。失败时你的修改还留在当前页面，不会被覆盖。

**Q：令牌过期了怎么办？**
A：按第三节重新生成一个新的令牌，再到 Streamlit Cloud 的 Secrets 里把 `CAMPUSMATE_GITHUB_TOKEN` 的值换掉并保存。

**Q：我的对话记录安全吗？**
A：数据只存在你自己的私有仓库里，只有拥有那个令牌的人（也就是你）能访问。但对话记录属于个人隐私，导出的备份包也别发给别人。

**Q：可以几个人用同一个应用吗？**
A：可以，每人注册自己的账号，数据互相隔离。但主要针对个人使用设计：如果两个人同时修改数据，后写的那个会收到「其他设备已更新」提示，需要刷新后重试。

---

## 八、安全提醒

- 绝不要公开 `campusmate-data` 仓库。
- 绝不要把令牌写进代码、提交到 Git 或发给别人。
- 导出的备份包里有对话记录，妥善保管。
- 密码以加盐哈希形式保存，即使有人拿到仓库文件也无法还原密码。

---

## 九、部署记录

- 2026-11-29：日程管理新增考试类型与课程单双周选项，提交新版本以触发云端重新部署。
