# Subhi

An AI participant in a Google Meet call that answers spoken questions about one project, using only that project's own material.

## Language

**Agent**:
Subhi, the AI that sits in a call as its own named participant and speaks for itself, never as the **Host**.
_Avoid_: Bot, assistant, notetaker

**Host**:
The person who runs the call, brings the **Agent** into it, and owns the **Subject Project**.
_Avoid_: User, owner, admin

**Speaker**:
Any human on the call, including the **Host**. Every Speaker may address the **Agent**.
_Avoid_: User, caller, attendee

**Subject Project**:
The single project the **Agent** knows about.
_Avoid_: Knowledge base, repo, context

**Source**:
A document or result belonging to the **Subject Project** that the **Agent** is allowed to rely on and name aloud.
_Avoid_: Context, data, reference

**Notes**:
The short summary of the **Subject Project** the **Agent** has in mind for every **Address**. A **Lookup** outranks the Notes.
_Avoid_: Knowledge base, context, memory

**Lookup**:
A check the **Agent** makes in the **Subject Project**'s code or recorded results while answering an **Address**. Code settles how something works; recorded results settle numbers. The Agent never says it checked something without one.
_Avoid_: Tool call, search, fetch

### Talking to the Agent

**Mention**:
The **Agent**'s name being said without a question for it. A Mention gets silence.
_Avoid_: Trigger, wake word

**Address**:
The **Agent**'s name together with a question or a claim to check, spoken by one **Speaker**. Only an Address gets a spoken reply, and each new question needs a new one.
_Avoid_: Trigger, invocation, wake word

### What the Agent says

**Explanation**:
A reply to an **Address** that asks how or why something in the **Subject Project** works.
_Avoid_: Answer, summary

**Confirmation**:
A reply stating that a **Speaker**'s claim matches a **Source**. Agreement without a Source is not a Confirmation.
_Avoid_: Agreement, validation

**Correction**:
A reply stating that a **Speaker**'s claim conflicts with a **Source**, giving the right fact and naming that Source. It applies to the **Host** as much as to anyone else.
_Avoid_: Disagreement, pushback

**Gap**:
A reply stating that no **Source** covers what was asked. The **Agent** says so instead of guessing.
_Avoid_: Fallback, unknown, error
