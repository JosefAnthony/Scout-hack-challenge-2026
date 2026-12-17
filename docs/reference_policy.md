# Reference Policy for Scout Inline Editing

## Policy Overview

This document defines the reference requirements for each task type supported by Scout's inline editing feature. The policy balances the need for sourced information with contributor experience and frontend/backend consistency.

## Reference Policy Matrix

| Task Type | Category | Reference Requirement | Rationale |
|-----------|----------|----------------------|-----------|
| `missing_birthdate` | claim | **Encouraged** | The hint already instructs contributors to "Cite the source when you add the date." Making it optionally required allows contributors to add birth dates without a reference while guiding them toward sourced entries. |
| `missing_genre` | claim | **Encouraged** | The hint suggests checking "album liner notes, streaming service profiles, or music journalism." Encouraging (not requiring) references supports genre accuracy without blocking submissions. |
| `missing_description` | description | **Optional** | Descriptions are free-text summaries; references to source material are not typically attached to descriptions in Wikidata. Optional allows contributors to add descriptions without reference overhead. |
| `missing_reference` | reference | **Required** | This task type's entire purpose is to add references to existing statements. Making references required is essential to the task's function. |
| `missing_official_website` | claim | **Encouraged** | The hint explicitly states: "Check the person's official site, a verified profile, or a reliable biography. Only add a site that is clearly official." Encouraging (not requiring) references supports verification without blocking website submissions. |
| `missing_place_of_birth` | claim | **Encouraged** | The hint says: "Use the specific city or town and cite the source." Encouraging references supports geolocation accuracy. |
| `missing_place_of_death` | claim | **Encouraged** | The hint says: "Check the person's Wikipedia article, obituaries, death certificates, or official biographies. Use the specific city or town and cite the source." Encouraging references supports death place accuracy. |

## Policy Rationale

- **Required** (`missing_reference`): This task type exists solely to add references. Without requiring references, the task would have no purpose.
- **Encouraged** (all other claim types): The frontend hints already guide contributors toward citing sources. Making references required would create unnecessary friction for simple edits (e.g., adding a birth date without an immediate source). The encouragement signals best practice while maintaining contributor experience.
- **Optional** (`missing_description`): Descriptions are inherently different from claims; they are narrative summaries rather than structured data with source attribution. Requiring references would be out of scope for this task type.

## Frontend Implementation

Each task type's form in `static/task-editor.js` already includes reference-related UI where applicable:

- `missing_reference`: Has a required statement select field (`requiresEntityData: true`, `entityPropertyId: "P27"`). No change needed; already aligned with "Required" policy.
- All other task types: Forms currently do not include reference fields. No change needed; aligns with "Encouraged"/"Optional" policy where references are guided by hint text rather than form fields.

The existing hint text in each task type's registration already encourages contributors to cite sources. No frontend label or validation changes are needed beyond what already exists.

## Backend Implementation

The backend validation and payload generation already follow the policy implicitly:

- `missing_reference`: The `buildPayload` function includes `statementId` from the statement select. The `missing_reference` task type in `services/task_edit_service.py` validates via `validate_inline_edit_request`, which currently does not check for reference presence (because references are required by form design, not backend enforcement for this task type).
- Other task types: The `validate_inline_edit_request` function in `services/task_edit_service.py` validates qid, taskType, and changes shape but does not enforce reference presence, aligning with the "Encouraged"/"Optional" policy.

No backend code changes are needed to enforce the policy, as the current implementation already supports the desired behavior. The frontend hints and form designs guide contributors toward best practices without blocking submissions.

## Related Implementation Tasks

No additional implementation tasks are required. The policy documents existing behavior and provides clarity for contributors and maintainers. Future work could include:

- Adding reference-related fields to other task types' forms if desired.
- Adding backend validation to check for reference presence on `missing_reference` submissions.
- Updating hint text to be more explicit about the encouragement nature.

## Decision Archive

All decisions were made to balance data quality with contributor experience. The policy reflects the principle that references should be encouraged where they add value (claims where sourcing is natural) and required where the task's purpose is reference addition (`missing_reference`), and optional where references are not the focus (`missing_description`).

---

*Policy generated on `2026-06-05` for Scout Hack Challenge 2026.*