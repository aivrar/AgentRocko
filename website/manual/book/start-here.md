# Start here

> This is the short, plain-language page for new users. It describes the development build as of 2026-10-30, read from source. Nothing was run, and the app is under construction, so a label may differ from what you see. The detailed chapters have the exact wording.

## What Agent Rocko is

Agent Rocko is a Windows app that runs on your own computer. You talk to an AI agent called Rocko, and Rocko can help you set up more tools, make speech, images, video and music, and keep track of the files it creates. You choose where the AI comes from: an AI account you already have, an API key, LM Studio, or a model on your own graphics card.

Opening the app does not create an account and does not download a model.

## Your first ten minutes

1. Open **Welcome**. It has three steps: Check your computer, Connect one AI, Talk to Rocko.
2. Choose one of the four ways to connect: **Use an AI account**, **Connect an API**, **Use LM Studio**, or **Run on this computer**. No graphics card? An account or an API works too.
3. Fill in the form and save it. Some choices need a restart, or need LM Studio to be running, or need a local model to be loaded first. Follow the status line on the page.
4. When Welcome shows **Open Chat**, press it.
5. Type a message and press **Send**. By default the mode is **Ask before actions**: if Rocko wants to do something that needs permission, you see a **Review request** button and decide.
6. Optional: choose **Let Rocko guide my setup** and ask it to help you add more.

Everything else can wait until you need it.

## How the window is laid out

- The **sidebar** on the left picks a *section*. The **tabs** along the top pick a *page* inside it.
- **Chat** is one agent. **Work** is everything that is running. **Create** is where you make things. **Media** keeps every file. **Projects** is for video projects. **Models** decides what can run. **Operations** is health and safety. **API** is for other programs. **Settings** holds preferences.
- The small **Page help** button in the page header explains the page you are on.

## I want to...

| I want to... | Go to |
| --- | --- |
| Connect an AI for the first time | Welcome → Start Here, or Models → Connect AI |
| Talk to Rocko | Chat → Chat |
| Make speech, or turn speech into text | Create → Speech |
| Make an image or a video clip | Create → Image & Video |
| Make music or sounds | Create → Music & Audio |
| Clean up or edit a recording | Create → Audio Edit & Finish |
| Find a file I made | Media → Library |
| Edit and render a video | Projects → All Projects, then Video Editor |
| Add an optional tool or engine | Models → Install |
| Start a model on my graphics card | Models → Load local |
| See what is running right now | Work → Active |
| Check whether the app is healthy | Operations → Overview, then Health |
| Find something I did in the past | Work → History |
| Change how the app looks | Settings → Appearance |

## Words you will see

- **Agent.** Something you can talk to and give work. **Rocko** is the top agent; it can have helpers.
- **Job.** One piece of running or finished work. You can open a job to see its progress.
- **File (artifact).** Anything Agent Rocko saves, such as audio, an image or a video. Each one has an ID so it can be found again.
- **Connection.** A way to reach an AI: an account, an API key, LM Studio, or a local model.
- **Engine.** A program that does one kind of work, such as speech or video. Engines are optional and are added in Models → Install.
- **Install vs. load.** *Installing* puts files on your computer. *Loading* starts a model in memory. They are separate steps.
- **Review.** Before anything big, a page shows what will happen, and you confirm. Nothing happens on the review step itself.

The full list is in the [glossary](16-glossary.md).

## When something does not work

| What you see | What to do |
| --- | --- |
| A page will not open | Press **Try again**. That only retries opening the page; it says nothing about whether any job worked. |
| I saved a connection but Rocko does not answer | Read the status on the page. Some connections need a restart, a running LM Studio, or a local model that is loaded. Saving a connection does not load a model. |
| I installed something but it does not work | Installing is not loading. Check Models → Engines for its state, then load the model if needed. |
| A job looks stuck | Open Work → Active and look at its detail. Refresh only re-reads status; it does not restart the job. Do not submit it a second time until you know what happened. |
| I pressed Cancel, but work continues | A cancel request is not proof that everything has stopped. Check the job's status. You can only cancel jobs you own. |
| A button is greyed out | The page says why, usually nearby. Common reasons are a review that has not been done, a missing engine, or work still in progress. |
| Rocko asks permission | In **Ask before actions** mode, open **Review request** and read it. Approval covers that one request and expires after 15 minutes. |
| My history looks empty | An empty search does not mean anything was deleted. Try a broader search in Work → History. |
| I cannot find a file I made | Search Media → Library. A file and a project are different things: files are in Media, projects are in Projects. |
| A tool is listed but not installed | A tool can be tested and approved for use and still be absent from your copy. Check Models → Engines, then Install. |

## How to read the rest of this book

Every page has a boxed **In plain words** note at the top: what the page is for, what to use it for, and where to go next. Read only that box to find your way around.

Below it come the details: what you see, every control, and what happens in empty, busy or error states. Lines such as *Renderer* and *Source read* are technical notes for people who want to trace behavior back to the code; you can skip them.

Where to go next: [The window](01-window.md), [Welcome and Home](02-welcome-home.md), [Chat](03-chat.md), [Everyday paths](14-everyday-paths.md) for step-by-step examples, and the [glossary](16-glossary.md).
