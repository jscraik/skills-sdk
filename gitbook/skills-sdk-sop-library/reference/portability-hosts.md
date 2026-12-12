# Portable contracts and host-specific behaviour

**Edition:** 0.1 · **Status:** Editorial draft; operational checks not performed · **Prepared:** 23 October 2026 · **Revised:** 11 December 2026

**Form:** Reference

## Evidence boundary

Primary documentation was checked on 23 October 2026. These links support the stated format/API distinctions; they do not prove acceptance, discovery, permissions or runtime behaviour on every host. For a candidate, record the selected version/commit or retained dated snapshot in the [contract register](contracts-gates.md); do not treat a moving URL as a pinned contract.

## Package and skill layout

* **Portable plugin contract:** Agent Plugins v1 requires root `plugin.json`. Current OpenAI packaging also supports it. OpenAI-specific `extensions.com.openai` replaces, rather than merges with, the `.codex-plugin/plugin.json` fallback. This is package-format support, not universal runtime parity. Sources: [Agent Plugins specification](https://agent-plugins.org/specification), [OpenAI plugin packaging](https://developers.openai.com/plugins/build/plugins).
* **Portable skill metadata:** Agent Skills defines six standard fields: `name`, `description`, `license`, `compatibility`, `metadata` and experimental `allowed-tools`; required/optional status follows that specification, not a claim that all six must be present. Its `name` must match the parent folder. Hosts can support additional fields or different defaults; validate the actual target as well. Sources: [Agent Skills specification](https://agentskills.io/specification), [Claude frontmatter](https://code.claude.com/docs/en/skills#frontmatter-reference).
* **Host overlay and discovery:** `agents/openai.yaml` is documented OpenAI UI, invocation-policy and tool-dependency metadata, not portable SKILL.md frontmatter. Local `.agents/skills` and `.claude/skills` discovery conventions and packaged skill paths are distinct concerns; directory layout does not establish a shared execution container. Sources: [OpenAI skills](https://learn.chatgpt.com/docs/build-skills), [Claude skill locations](https://code.claude.com/docs/en/skills#choose-where-skills-load).

### Separate source maintenance from delivered skills

The source repository's owned-folder `AGENTS.md` chain, project root documents, regression tests and review records govern maintenance. They are not universal runtime contents of a portable skill. Build the delivered projection from the selected package, host and release contract: preserve required instructions, references, scripts, assets, host metadata, licences/notices and any release README required by that contract. Exclude maintenance-only material from ordinary skill loading; do not remove a file that the actual runtime route needs.

For Jamie-authored packages using the [disclosure profile](validation-details.md#check-progressive-disclosure-for-each-skill), keep its maintainer record and evidence outside all skill runtime roots. Verify the complete source-to-archive mapping, applicable attribution and required-resource closure. A smaller archive is not evidence of better behaviour or a replacement for those checks. Existing source-folder requirements remain in force for the source tree.

### Check destination replacement and overlay semantics

Before an authorised destination update, establish from the provider's current contract whether the operation replaces the complete package, overlays supplied files or preserves particular members. A smaller source tree or archive does not establish removal at the destination. Unknown save semantics leave the affected delivery claim unresolved.

Capture a fresh, complete destination file inventory and its revision or release identifier. Compare them with the intended distribution and authorised change scope. Identify exact additions, replacements, retained files and intentional removals; preserve unrelated or provider-owned members. An omission from an incomplete inventory or a partial payload is not removal authority.

Where omitted files survive an overlay, use the provider's supported explicit removal operation with exact paths taken from that observed destination inventory. Do not use globs, guessed paths or an unreviewed blanket deletion. Bind the removal plan to that destination revision and the intended candidate; use the supported expected-revision/release guard where available. If the destination changed, reread it and reconcile the plan before retrying.

After the save, read back the destination identity and complete expected final membership, including the absence of intentionally removed files and preservation of required resources and unrelated members. Inspect relevant contents or digests under the existing readback contract. Record unknown or unavailable coverage separately; an upload acknowledgement or clean archive alone cannot establish a clean delivered package. These checks do not grant deletion, installation or release authority and do not replace the applicable gates.

## Permissions are not declarations alone

Portable `allowed-tools` is experimental preapproval with host-dependent support. Claude documents that it does not restrict which tools can be called; other calls remain governed by permission settings. Verify any separate deny control against the target version rather than inferring a sandbox from a list. MCP tool annotations are untrusted unless supplied by trusted servers and are not enforcement. Package path-containment checks do not sandbox subprocesses or runtime paths.

Sources: [Agent Skills specification](https://agentskills.io/specification), [Claude preapproval](https://code.claude.com/docs/en/skills#pre-approve-tools-for-a-skill), [MCP tool annotations](https://modelcontextprotocol.io/specification/2025-11-25/server/tools), [Agent Plugins specification](https://agent-plugins.org/specification).

Statically compare declarations with tools, scripts/hooks and data flows actually referenced. Record unused, undeclared, dynamic and uninspectable capabilities as findings to interpret under the contract, not automatic proof of a security violation. Runtime enforcement claims require separately authorised observation of the actual host controls. User-reported “7/7” seeded static declared-versus-used checks are supplied, independently unverified fixture evidence; runtime traces were not checked. They do not establish runtime enforcement, completeness or portability.

## Skills, MCP prompts and structured inputs

Skills can bundle instructions, scripts, references and assets; choosing them as the main knowledge/workflow unit and using prompts as launchers is an architectural choice, not a protocol requirement. MCP prompts are designed for user control but do not mandate a particular menu. `prompts/get.arguments` is a string-valued map with named argument metadata, not a general JSON-Schema invocation contract. Returned prompt messages may contain text, images, audio and embedded resources.

Portable Agent Skills does not define an invocation-input schema; bundled scripts or host integrations can validate structured inputs. Document the actual parser/schema, validation failures and execution authority where used. MCP tools separately support `inputSchema` and optional `outputSchema`. Do not infer that all skill inputs or MCP messages are plain text.

Sources: [MCP prompts](https://modelcontextprotocol.io/specification/2025-11-25/server/prompts), [MCP schema](https://modelcontextprotocol.io/specification/2025-11-25/schema), [Agent Skills specification](https://agentskills.io/specification).

## Shared guidance and destination profiles

Keep shared meaning, evidence, authorship, privacy and authority requirements at their owning source. Scope platform preferences, native editing operations and workflow checks to the selected delivery profile. Propagate a shared amendment through affected packaged, personal and contained copies while recording legitimate differences; matching names or text does not establish host parity. A social-post length, hashtag or scheduling preference is not a general Word, Excel, PowerPoint or LinkedIn requirement.

A contained skill must carry the guidance its intended task requires, or identify a supported external prerequisite and an honest fallback. Do not require a private workspace path, sibling package or executable helper merely because another host has one. Preserve the caller's task stage and return once from a delegated pass; a narrow edit or audit does not restart planning, retrieval, logging or publishing workflows.

Keep essential qualifications in the material the intended recipient actually receives. Moving a limit solely into speaker notes, a self-reply, a comment or another tab is insufficient when the visible claim needs it. Separate unavailable editing from unavailable rendering or other checks: provide located replacements when editing is unavailable; retain an applied edit and report its unperformed check accurately when only verification is unavailable.

## Verify an SDK development environment in a fresh Cloud chat

Record the published environment revision or available configuration identifier and the checkout commit. After a toolchain or network change, start a fresh chat using the published environment. Verify that `mise exec` resolves the pinned Python, uv, Ruff and Vale versions from the SDK checkout. A binary on `PATH` alone leaves the repository’s tool resolution unverified.

Where the task calls for full repository validation, run `bash scripts/validate-repository.sh` from the SDK root. Record its final exit status and check whether tests, distribution builds and installed-wheel checks finished. If a stage is blocked, record the first failing step and which later checks remain unverified. A successful setup chat provides evidence for that chat. Use the fresh chat’s result to establish what the published environment starts with.

Check an external dependency through the actual authorised read or action the task needs. A page rendering while signed out can show that the site loads while the review remains inaccessible. Preserve access limits and keep older chats outside a fresh-chat result unless checked separately. [SDK repository validator](https://github.com/jscraik/skills-sdk/blob/2dab1bdeea582ba809e04386845470f6df9a54be/scripts/validate-repository.sh).

The 6 December fresh-runtime report recorded exit `0` at commit `2dab1bdeea582ba809e04386845470f6df9a54be`, with 5,606 tests, distribution builds and installed-wheel checks completing. This is a reported result for one environment and commit. The underlying logs, retirement of older chats and local backup verification remained outside that result.

## Apply without overclaiming

Choose supported targets; separate static package closure, host discovery, invocation, delivered guidance, runtime permissions and useful behaviour. Keep unknowns explicit. These references add no candidate execution, installation or distribution authority. Use valid task authority and the applicable [execution prerequisites](status-evidence.md) for host verification.
