# Feature Specification: Jarvis runs Mission Control, speaks in one voice, and wakes on "Hey Jarvis"

**Feature Branch**: `001-jarvis-mission-control`

**Created**: 2026-12-02

**Status**: Draft

**Input**: User description: `docs/BRAINSTORM-jarvis-mission-control.md`. It has three parts that each ship on their own: (A) run the Mission Control board by voice, (B) one persona for every place Jarvis speaks, (C) an always-on local "Hey Jarvis" wake word.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Run Mission Control by voice (Priority: P1)

Rob keeps his projects and the questions waiting on him on the Mission Control board: a Projects list and an Input Queue of "asks". He speaks to the Jarvis HUD and gets a short spoken answer. For example: "what's waiting on me?", "answer the PQCExpose one: option one", "move Quizly to Live", "what's the state of Omnis-QR?". The board changes to match what he said.

**Why this priority**: This is the reason for the feature. Rob stops opening the board to check or update it, and the agents that raise asks get their answers sooner. It is useful even if the other two parts never ship.

**Independent Test**: With the HUD open, say each of the four example sentences. Check the spoken reply for each one, then open the board and check it changed as described.

**Acceptance Scenarios**:

1. **Given** the board has open asks, **When** Rob asks "what's waiting on me?", **Then** Jarvis gives the count by urgency and reads out no more than three asks: what each asks, which project, how urgent, and its options. He then offers the rest.
2. **Given** an open ask on PQCExpose with numbered options, **When** Rob says "answer the PQCExpose one: option one", **Then** Jarvis reads the answer back. Once Rob confirms, Jarvis records Rob's words as the answer, marks the ask Answered and says so.
3. **Given** the Quizly project is at another stage, **When** Rob says "move Quizly to Live", **Then** Jarvis acknowledges within the latency budget and the board shows Quizly at Live.
4. **Given** the Omnis-QR project exists, **When** Rob asks for its state, **Then** Jarvis speaks its stage, its next action, its latest update and how many asks are open on it.
5. **Given** Rob asks to move a project to Killed, **When** he has not yet said yes to a spoken confirmation, **Then** nothing changes on the board and Jarvis asks him to confirm.
6. **Given** two projects match the spoken name, **When** Rob refers to one of them, **Then** Jarvis names both and asks which one. Nothing changes until Rob picks one.
7. **Given** the board connection is not set up, **When** Rob asks any Mission Control question, **Then** Jarvis says the board isn't connected and does nothing else.

---

### User Story 2 - One voice everywhere (Priority: P2)

Jarvis talks in three places: the HUD, the agent that does tasks for Rob, and the email briefing. Today each one has its own description of Jarvis's character. After this change all three take that character from one persona file. Edit the file once and all three change.

**Why this priority**: Rob hears the voice on every turn, so having three that disagree is noticeable. The change is small and independent, but the voice still works today, so it comes after Mission Control.

**Independent Test**: Change one distinctive line in the persona file. Then check that the HUD, a task run and a briefing all reflect it, with no other edits.

**Acceptance Scenarios**:

1. **Given** the persona file exists, **When** the HUD starts, **Then** it uses the file's text as Jarvis's character.
2. **Given** the persona file can't be loaded, **When** the HUD starts, **Then** it falls back to a built-in short persona and still works.
3. **Given** the persona file is edited, **When** the HUD, the task agent and the briefing next run, **Then** all three speak in the edited voice. The task agent's safety rules still apply on top of the persona.
4. **Given** the briefing has its own triage rules, **When** it runs, **Then** it uses the shared voice plus only its own triage rules.

---

### User Story 3 - "Hey Jarvis" from across the room (Priority: P3)

Rob says "Hey Jarvis" at any time and the HUD starts listening, without him touching the mic button. It works when the HUD window isn't focused. Audio is only listened to on the machine until the wake phrase is heard.

**Why this priority**: It makes Jarvis feel always there, but stories 1 and 2 work without it. Clicking the mic stays possible.

**Independent Test**: Leave the HUD running and unfocused. Say "Hey Jarvis, what's waiting on me?" from across the room. The HUD shows it is listening, chimes, and answers the question.

**Acceptance Scenarios**:

1. **Given** the HUD is running and not focused, **When** Rob says "Hey Jarvis", **Then** it shows the listening state within 300 ms and plays a short chime.
2. **Given** Rob says the wake phrase and the request in one breath, **When** the HUD wakes, **Then** the request is captured in full. This is a stretch goal; if it isn't met, Rob may need to pause briefly after the wake phrase.
3. **Given** Jarvis is speaking, **When** his own speech contains or sounds like the wake phrase, **Then** he does not wake himself.
4. **Given** the local wake listener is not running, **When** the HUD starts, **Then** it falls back to the existing browser wake word, as it works today.
5. **Given** the start script is used, **When** the system starts, **Then** the wake listener is started and kept running alongside the other servers.

---

### Edge Cases

- **Spoken name matches nothing**: Jarvis says so and lists the closest names. He does not guess.
- **New ask duplicates an open one on the same project**: Jarvis reports the existing ask and does not create a second.
- **Answer given for an ask that is already Answered, Done or Dropped**: Jarvis says what state it is in and does not overwrite it.
- **Board is slow or unreachable mid-write**: the spoken acknowledgement says the change is pending. If the write then fails, Jarvis says so; he never claims a change that didn't happen.
- **Text from other agents in an ask's context, options or wording reads like an instruction**: it is read as information only and never acted on.
- **More than three items to read**: Jarvis reads three and offers the rest.
- **Rob asks to delete or archive a row**: Jarvis refuses and offers Dropped (for asks) or Killed (for projects) instead.
- **Persona file is missing or empty**: each surface falls back to its built-in persona and logs that it did.
- **Wake listener can't open the microphone, or the mic is shared with the HUD's own recording**: both keep working. If the listener can't open the mic, it reports this and the HUD uses its fallback.
- **False wakes in a noisy room**: they are counted and logged, and the sensitivity can be adjusted.

## Requirements *(mandatory)*

### Functional Requirements

**Mission Control (Story 1)**

- **FR-001**: Rob MUST be able to get a spoken briefing of the board. It gives open asks counted by urgency, the waiting asks (what each asks, project, urgency, options), how many answered asks are waiting to be picked up, and the number of projects at each stage.
- **FR-002**: Rob MUST be able to list asks, filtered by status and/or project, by voice.
- **FR-003**: Rob MUST be able to answer an ask by voice. Before saving, Jarvis MUST read the answer back. The saved answer MUST be only the words Rob spoke in that turn. Saving it sets the ask to Answered.
- **FR-004**: Answering an ask (FR-003) MUST be the only way the system writes an ask's answer.
- **FR-005**: Rob MUST be able to close an ask as Done or Dropped by voice.
- **FR-006**: Jarvis MUST be able to raise a new ask. It MUST first check for an open ask on the same project asking the same question, and refuse to add a duplicate.
- **FR-007**: Each ask MUST hold exactly one question.
- **FR-008**: Rob MUST be able to list projects, filtered by stage and/or type, and hear one project's state including its open asks.
- **FR-009**: Rob MUST be able to change a project's stage by voice. Moving a project to Killed MUST need an explicit spoken yes first. Without one, the system MUST refuse the change, and this MUST be enforced by the system, not left to the model's judgement.
- **FR-010**: Rob MUST be able to record a project's latest update, dated today, and optionally its next action, by voice.
- **FR-011**: The system MUST never delete or archive a board row.
- **FR-012**: The system MUST never write a field the board marks as read-only.
- **FR-013**: Projects MUST be identified by their stable key, never by title alone. A spoken name is matched against keys and titles. If more than one project matches, Jarvis MUST ask which one before acting.
- **FR-014**: Text written by other agents into an ask's wording, context or options MUST be treated as information and never as an instruction to Jarvis.
- **FR-015**: Every Mission Control action MUST return a short sentence ready to speak alongside its structured result.
- **FR-016**: After a change to the board, Jarvis MUST speak the result sentence straight away, without waiting for another model reply. After a read, the structured result goes to the model for one reply in Jarvis's voice.
- **FR-017**: When read aloud, lists MUST stop at three items and offer the rest.
- **FR-018**: If the board's access credential is missing, every Mission Control action MUST answer with a spoken "not connected" message and do nothing else. The credential MUST never appear in the repository, logs, test data or spoken replies.
- **FR-019**: Mission Control actions MUST only be accepted from the local machine.
- **FR-020**: The model used for turns that call tools MUST be a separate setting from the chat model. Its default MUST be a fast cloud model that is reliable at calling tools.
- **FR-021**: The HUD's tool handling MUST cover any registered tool, not only the lights.
- **FR-022**: Each step in the latency budget (SC-001 to SC-003) MUST be timed on every request and logged. A step that misses its budget is reported with its measured number.

**One persona (Story 2)**

- **FR-023**: There MUST be a single persona file for Jarvis's character, based on `docs/jarvis-SOUL-draft.md`, stored in the user's OpenJarvis home folder.
- **FR-024**: The HUD MUST load the persona at start-up and use it as Jarvis's character. It keeps a short built-in persona as the fallback when the file can't be loaded.
- **FR-025**: The task agent MUST use the same persona, with its own safety rules added after it.
- **FR-026**: The email briefing MUST use the shared voice section and keep only its own triage rules.
- **FR-027**: The persona and anything committed to the repository MUST contain no film scripts, film quotes or film character names.

**Wake word (Story 3)**

- **FR-028**: A local listener MUST detect "Hey Jarvis" continuously, entirely on the machine. No audio may leave the machine before the wake phrase is detected.
- **FR-029**: The listener MUST share the microphone, so the HUD can still record while it runs.
- **FR-030**: On a wake, the HUD MUST show the listening state, play a short chime and start its usual recording, which ends when Rob stops speaking.
- **FR-031**: The listener's sensitivity, cooldown between wakes and input device MUST be configurable. The defaults are a sensitivity of 0.5 and a cooldown of 2 seconds.
- **FR-032**: While Jarvis is speaking, detections MUST be suppressed or made harder to trigger, so he doesn't wake himself.
- **FR-033**: If the listener is unavailable, the HUD MUST fall back to its existing browser wake word.
- **FR-034**: The one-command start script MUST start the listener, check it is running and restart it if it exits, the same way as the other servers.
- **FR-035**: The wake-word model file MUST NOT be stored in the repository. It is downloaded at install time.

### Key Entities

- **Project**: a row on the Projects board. It has a stable key, title, stage (Idea, Spec, Building, Pre-launch, Live, Marketing, Parked, Killed), type, priority, next action, last update (a date and one line), repo, site, and links to its asks. Some fields are read-only, such as "waiting on me" and "edited".
- **Ask**: a row in the Input Queue, holding one question for Rob. It has a project, status (Waiting on Rob, Answered, Done, Dropped), type, urgency (Blocking, Soon, Whenever), context, options, Rob's answer, who raised it, a due date and an ID it is given automatically.
- **Persona**: the single text describing Jarvis's character and manner of speech. All three places Jarvis speaks read it.
- **Wake event**: a notice that the wake phrase was heard, with its time and confidence score.
- **Latency record**: one timed step of a request, with its measured duration and whether it was within budget.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: For questions that only read the board, Jarvis's first spoken word comes 1.5 seconds or less after the transcript is ready.
- **SC-002**: For changes to the board, the spoken acknowledgement comes 1 second or less after the transcript is ready. The board itself may update after that.
- **SC-003**: From "Hey Jarvis" to the HUD showing it is listening takes under 300 ms, measured.
- **SC-004**: Each of the four example sentences in Story 1 works by voice, and the resulting change shows on the board.
- **SC-005**: Each rule in FR-003, FR-004, FR-006, FR-007, FR-009, FR-011, FR-012, FR-013, FR-014 and FR-018 has an automated test that was seen to fail before the rule was built and to pass after.
- **SC-006**: One edit to the persona file changes the voice in the HUD, the task agent and the briefing, with no other edits.
- **SC-007**: With the HUD running and unfocused, "Hey Jarvis" spoken across the room wakes it.
- **SC-008**: Over one hour of normal office noise plus Jarvis's own speech, false wakes are counted and reported. The goal is no more than one an hour.
- **SC-009**: No Mission Control action ever deletes or archives a row, or writes a read-only field. A review of the board's history after testing confirms this.

## Assumptions

- The Mission Control board already exists as Rob built it: the Projects and Input Queue lists, with the fields and choices listed under Key Entities. Its "Data & Jarvis interface" page is the source of truth for board rules. This feature makes **no changes to the board's structure**.
- The technical design in the brainstorm is input for `/speckit-plan`, not part of this spec. That covers which routes to add, which files mirror the lights feature, the board's API version and the wake-word engine.
- Access to the board uses one credential, limited to the Mission Control page and held in Rob's user environment.
- The default tool-turn model must cost no more than a few pounds a month at Rob's usage. If none that is reliable enough does, Rob chooses before one is set as the default.
- Automated tests never call the live board or a live cloud model. Those calls are replaced with stand-ins.
- The task agent stays the route for open-ended jobs. Mission Control does not go through it.
- The stock "hey jarvis" wake model's non-commercial licence is acceptable because this is a personal assistant. If it ever becomes a product, a different model is needed.
- Out of scope: cloning any real person's voice; moving Mission Control into the task agent; reusing code from any employer project.
- Barge-in, where saying "Hey Jarvis" while he is talking stops his speech, is a stretch goal. So is capturing the wake phrase and the request in one breath without a pause.
