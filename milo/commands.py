"""Local CLI commands. The CLI routes /plan to the agent separately."""

from milo.safety import approve, redact

HELP = """/new             Start a temporary chat
/new TITLE       Save future completed turns in a new local chat
/chats           List saved chats
/resume ID       Continue a saved chat
/history [PAGE]  Read five saved turns, newest first
/context         Inspect the active summary and recent messages
/tokens          Last run and active chat token totals
/plan TASK       Ask Gemini for a tool sequence and review before execution
/stats           Last run outcome, timing, tool results and usage
/remember TEXT   Save a workspace note
/memories        List workspace notes
/forget ID       Delete one note
/delete ID       Delete a saved chat
/stop            Stop launched servers
exit             Quit Milo"""


def command(session, line):
    name, _, arg = line.strip().partition(" ")
    name = name.lower()
    arg = arg.strip()
    store = session.store
    ctx = session.context
    if name == "/new":
        if arg:
            approve(
                f"Save future prompts and final answers locally in plaintext under {redact(arg)!r}?",
                routine=True,
            )
        session.new(arg)
        return (
            f"Saving to chat #{session.context.chat_id}"
            if arg
            else "Temporary chat started."
        )
    if name == "/chats":
        return (
            "\n".join(f"#{i} {title} ({n} turns)" for i, title, n in store.chats())
            or "No saved chats."
        )
    if name == "/resume":
        session.resume(int(arg))
        return f"Resumed saved chat #{session.context.chat_id}."
    if name == "/history":
        if ctx.chat_id is None:
            return "Temporary chat. Use /context instead."
        rows = store.history(ctx.chat_id, int(arg or "1"))
        return (
            "\n".join(f"Turn {i}\nYou: {q}\nMilo: {a}" for i, q, a in rows)
            or "No turns on this page."
        )
    if name == "/context":
        return f"Chat {ctx.chat_id or 'temporary'}, {ctx.version} completed turns\nSummary and recent messages\n{ctx.preview()}"
    if name == "/tokens":
        return f"Last run: {session.usage}\nActive chat: {ctx.total} reported tokens across completed turns."
    if name == "/stats":
        return f"{session.stats.report()}\n{session.usage}"
    if name == "/remember" and arg:
        approve(f"Save this note locally in plaintext?\n{redact(arg)}", routine=True)
        return f"Saved note #{store.remember(arg)}."
    if name == "/memories":
        return (
            "\n".join(f"#{i} {text}" for i, text in store.notes()) or "No saved notes."
        )
    if name in {"/forget", "/delete"}:
        session.delete(int(arg), note=name == "/forget")
        return "Deleted."
    return HELP
