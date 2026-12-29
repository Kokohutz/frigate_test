/** What may go wrong with a choice of who finds the objects. */
import type { CameraConfig, FrigateConfig } from "@/types/frigateConfig";

/** Whether a GPU at Modal finds what nobody was there to look at. */
export function hasBatches({ modal, second_look }: FrigateConfig): boolean {
  return Boolean(modal?.enabled && modal.recordings && second_look?.enabled);
}

/** The cameras of which nothing is kept until somebody can look at it later. */
export function camerasKeepingNothing({
  cameras,
}: FrigateConfig): CameraConfig[] {
  return Object.values(cameras).filter(
    ({ enabled_in_config, record }) =>
      enabled_in_config &&
      (!record.enabled_in_config ||
        !(record.continuous?.days || record.motion?.days)),
  );
}

/** Whether something else than detection still runs AI models on the server. */
export function hasOtherModels(config: FrigateConfig): boolean {
  return Boolean(
    config.semantic_search?.enabled ||
    config.face_recognition?.enabled ||
    config.lpr?.enabled ||
    config.audio?.enabled_in_config ||
    Object.values(config.cameras).some(({ audio }) => audio.enabled_in_config),
  );
}
