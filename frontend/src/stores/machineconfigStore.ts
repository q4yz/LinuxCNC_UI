// Machineconfig module Pinia store.

import { defineStore } from "pinia";
import { computed, ref, shallowReactive } from "vue";

import { useConsoleStore } from "./console";
import {
  describeError as describeErrorShared,
  errorStatus,
  reportCommandFailure,
} from "../core/error-format";
import { CommandResult } from "../entities/common/CommandResult";
import { machineconfigFacade } from "../facades/machineconfigFacade";
import type { FileEntry } from "../entities/files";

const STORE_ID = "machineconfig";

interface ProfilesTree {
  root: string;
  entries: FileEntry[];
}

export interface MachineGenerateOutcome {
  status: "ok" | "conflict" | "error";
  machine: string | null;
  existing: string[];
}

export const useMachineConfigStore = defineStore(STORE_ID, () => {
  const consoleStore = useConsoleStore();

  // --- Reactive state ---------------------------------------------- //

  // ``shallowReactive``: entries are replaced as a whole on reload; a
  // deep proxy would unwrap the ``FileEntry`` class's private fields.
  const profilesTree = shallowReactive<ProfilesTree>({ root: "profiles", entries: [] });
  const selectedProfilePath = ref<string>("");

  const machinesTree = shallowReactive<ProfilesTree>({ root: "machines", entries: [] });

  const isBusy = ref<boolean>(false);

  // Why the last generate of a profile failed, keyed by profile path —
  // behind the "!" next to its Generate button until a generate succeeds.
  const generateProblems = ref<Record<string, string[]>>({});

  // --- Derived state ----------------------------------------------- //

  const selectedProfile = computed<FileEntry | null>(() => {
    const path = selectedProfilePath.value;
    if (!path) return null;
    return profilesTree.entries.find((e) => e.path === path && e.isFile) || null;
  });

  // --- Error-mapping helper --------------------------------------- //
  //
  // The generated client throws ``ApiError`` on failure; plain
  // ``Error`` instances bubble through unchanged. The store wants
  // the same operator-readable message it used to get from the
  // legacy wrapper. Shared with ``stores/macrosStore.ts`` and
  // ``components/FileManager.vue`` via ``core/error-format.js`` so
  // a future envelope shape change lives in one place.
  // @intent:INT-0534 Machineconfig module Pinia store
  const describeError = (error: unknown): string =>
    describeErrorShared(error) || "Unknown error";

  // @intent:INT-0534 Machineconfig module Pinia store
  function commandResultFromCaught(
    error: unknown,
    commandId: string,
  ): CommandResult {
    return CommandResult.failure(describeError(error), {
      commandId,
      statusCode: errorStatus(error),
    });
  }

  // --- Loader actions --------------------------------------------- //
  //
  // Loader (read) actions keep the legacy void return shape — they
  // log their own errors via ``consoleStore.error`` because their
  // failure is informational (background refetch), not an operator
  // action.

  // @intent:INT-0534 Machineconfig module Pinia store
  async function loadProfilesTree(): Promise<void> {
    try {
      profilesTree.entries = await machineconfigFacade.listProfiles();
    } catch (error: unknown) {
      const result = commandResultFromCaught(error, "load-profiles-tree");
      reportCommandFailure("load profiles tree", result);
    }
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function loadMachinesTree(): Promise<void> {
    try {
      machinesTree.entries = await machineconfigFacade.listMachines();
    } catch (error: unknown) {
      const result = commandResultFromCaught(error, "load-machines-tree");
      reportCommandFailure("load machines tree", result);
    }
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function loadAll(): Promise<void> {
    await Promise.all([
      loadProfilesTree(),
      loadMachinesTree(),
    ]);
  }

  // --- Profile actions -------------------------------------------- //

  // @intent:INT-0534 Machineconfig module Pinia store
  function selectProfile(path: string): void {
    selectedProfilePath.value = path || "";
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function readProfileContent(path: string): Promise<string | null> {
    try {
      const response = await machineconfigFacade.readProfile(path);
      return response.content || "";
    } catch (error: unknown) {
      consoleStore.error(`Failed to read ${path}: ${describeError(error)}`);
      return null;
    }
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function saveProfile(path: string, content: string): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.writeProfile(path, content);
    if (result.failed) {
      reportCommandFailure(`save profile ${path}`, result);
    } else {
      consoleStore.success(`Saved ${path}`);
      await loadProfilesTree();
    }
    isBusy.value = false;
    return result;
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function createFolder(path: string): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.createFolder(path);
    if (result.failed) {
      reportCommandFailure(`create folder ${path}`, result);
    } else {
      consoleStore.success(`Created folder ${path}`);
      await loadProfilesTree();
    }
    isBusy.value = false;
    return result;
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function createFile(path: string): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.createFile(path);
    if (result.failed) {
      reportCommandFailure(`create file ${path}`, result);
    } else {
      consoleStore.success(`Created file ${path}`);
      await loadProfilesTree();
    }
    isBusy.value = false;
    return result;
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function uploadProfiles(
    directory: string,
    files: File[],
  ): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.uploadProfile(directory, files);
    if (result.failed) {
      reportCommandFailure("upload profiles", result);
    } else {
      consoleStore.success(`Uploaded ${files.length} profile file(s)`);
      await loadProfilesTree();
    }
    isBusy.value = false;
    return result;
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function renameProfile(
    source: string,
    destination: string,
  ): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.renameProfile(source, destination);
    if (result.failed) {
      reportCommandFailure(`rename ${source} -> ${destination}`, result);
    } else {
      consoleStore.success(`Renamed ${source} -> ${destination}`);
      if (selectedProfilePath.value === source) {
        selectedProfilePath.value = destination;
      }
      await loadProfilesTree();
    }
    isBusy.value = false;
    return result;
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function copyProfile(source: string, destination: string): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.copyProfile(source, destination);
    if (result.failed) {
      reportCommandFailure(`copy ${source} -> ${destination}`, result);
    } else {
      consoleStore.success(`Copied ${source} -> ${destination}`);
      await loadProfilesTree();
    }
    isBusy.value = false;
    return result;
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function deleteProfile(path: string, recursive = false): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.deleteProfile(path, recursive);
    if (result.failed) {
      reportCommandFailure(`delete profile ${path}`, result);
    } else {
      consoleStore.success(`Deleted ${path}`);
      if (selectedProfilePath.value === path || selectedProfilePath.value.startsWith(`${path}/`)) {
        selectedProfilePath.value = "";
      }
      await loadProfilesTree();
    }
    isBusy.value = false;
    return result;
  }

  // --- Machines (template generation + CRUD) ---------------------- //

  /**
   * Generate the machine template set from a profile. A structured
   * 409 (machine already exists) resolves as ``status: "conflict"``
   * WITHOUT toasting — the caller drives the "override?" confirm
   * modal and retries with ``confirmOverride: true``.
   */
  // @intent:INT-0534 Machineconfig module Pinia store
  async function generateMachine(
    profilePath: string,
    opts: { targetFolder?: string; confirmOverride?: boolean } = {},
  ): Promise<MachineGenerateOutcome> {
    if (!profilePath) {
      return { status: "error", machine: null, existing: [] };
    }
    isBusy.value = true;
    const outcome = await machineconfigFacade.generateMachine({
      profile_path: profilePath,
      target_folder: opts.targetFolder ?? "",
      confirm_override: opts.confirmOverride ?? false,
    });
    isBusy.value = false;

    const { [profilePath]: _previous, ...otherProblems } = generateProblems.value;
    generateProblems.value = outcome.problems.length
      ? { ...otherProblems, [profilePath]: outcome.problems }
      : otherProblems;

    if (outcome.result.ok) {
      consoleStore.success(
        `Successfully generated the HAL / INI files for ${outcome.machine ?? profilePath}.`,
        { popup: true, title: "Generate" },
      );
      await loadMachinesTree();
      return { status: "ok", machine: outcome.machine, existing: [] };
    }
    if (outcome.existsConflict) {
      return {
        status: "conflict",
        machine: outcome.existsConflict.machine,
        existing: outcome.existsConflict.existing,
      };
    }
    reportCommandFailure("generate machine", outcome.result);
    return { status: "error", machine: outcome.machine, existing: [] };
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function readMachineContent(path: string): Promise<string | null> {
    try {
      const response = await machineconfigFacade.readMachine(path);
      return response.content || "";
    } catch (error: unknown) {
      consoleStore.error(`Failed to read ${path}: ${describeError(error)}`);
      return null;
    }
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function saveMachine(path: string, content: string): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.writeMachine(path, content);
    if (result.failed) {
      reportCommandFailure(`save machine file ${path}`, result);
    } else {
      consoleStore.success(`Saved ${path}`);
      await loadMachinesTree();
    }
    isBusy.value = false;
    return result;
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function createMachineFolder(path: string): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.createMachineFolder(path);
    if (result.failed) {
      reportCommandFailure(`create folder ${path}`, result);
    } else {
      consoleStore.success(`Created folder ${path}`);
      await loadMachinesTree();
    }
    isBusy.value = false;
    return result;
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function createMachineFile(path: string): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.createMachineFile(path);
    if (result.failed) {
      reportCommandFailure(`create file ${path}`, result);
    } else {
      consoleStore.success(`Created file ${path}`);
      await loadMachinesTree();
    }
    isBusy.value = false;
    return result;
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function uploadMachines(
    directory: string,
    files: File[],
  ): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.uploadMachine(directory, files);
    if (result.failed) {
      reportCommandFailure("upload machine files", result);
    } else {
      consoleStore.success(`Uploaded ${files.length} machine file(s)`);
      await loadMachinesTree();
    }
    isBusy.value = false;
    return result;
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function renameMachine(
    source: string,
    destination: string,
  ): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.renameMachine(source, destination);
    if (result.failed) {
      reportCommandFailure(`rename ${source} -> ${destination}`, result);
    } else {
      consoleStore.success(`Renamed ${source} -> ${destination}`);
      await loadMachinesTree();
    }
    isBusy.value = false;
    return result;
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function copyMachine(source: string, destination: string): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.copyMachine(source, destination);
    if (result.failed) {
      reportCommandFailure(`copy ${source} -> ${destination}`, result);
    } else {
      consoleStore.success(`Copied ${source} -> ${destination}`);
      await loadMachinesTree();
    }
    isBusy.value = false;
    return result;
  }

  /** ``config_<mcu>.txt`` / ``firmware.bin`` -> the machine's Remora board. */
  // @intent:INT-0534 Machineconfig module Pinia store
  async function uploadToBoard(path: string): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.uploadToBoard(path);
    if (result.failed) {
      reportCommandFailure(`upload ${path} to the board`, result);
    } else {
      consoleStore.success(result.message || `Uploaded ${path} to the board`, {
        popup: true,
        title: "Upload to board",
        lifetime: 15,
      });
    }
    isBusy.value = false;
    return result;
  }

  // @intent:INT-0534 Machineconfig module Pinia store
  async function deleteMachine(path: string, recursive = false): Promise<CommandResult> {
    isBusy.value = true;
    const result = await machineconfigFacade.deleteMachine(path, recursive);
    if (result.failed) {
      reportCommandFailure(`delete machine entry ${path}`, result);
    } else {
      consoleStore.success(`Deleted ${path}`);
      await loadMachinesTree();
    }
    isBusy.value = false;
    return result;
  }

  // --- Public surface --------------------------------------------- //

  return {
    profilesTree,
    selectedProfilePath,
    selectedProfile,
    machinesTree,
    isBusy,
    generateProblems,
    loadProfilesTree,
    loadMachinesTree,
    loadAll,
    selectProfile,
    readProfileContent,
    saveProfile,
    createFolder,
    createFile,
    uploadProfiles,
    renameProfile,
    copyProfile,
    deleteProfile,
    generateMachine,
    readMachineContent,
    saveMachine,
    createMachineFolder,
    createMachineFile,
    uploadMachines,
    renameMachine,
    copyMachine,
    deleteMachine,
    uploadToBoard,
  };
});
