/**
 * Looks at pictures on the CPU of the device that has the page open. All that needs the
 * model is done here, as it takes up too much memory to have it twice.
 */
import { findPackages } from "@/lib/package-recognition/compare";
import { answerQuestions } from "@/lib/workerCalls";
import { describePictures } from "./describe";
import { openPictureModel } from "./model";
import type {
  Meanings,
  PictureRequest,
  PictureResponse,
  Places,
} from "./protocol";

answerQuestions(
  async (
    request: PictureRequest,
  ): Promise<PictureResponse<Places | Meanings>> => {
    const { model, baseUrl } = request;
    let begin = performance.now();
    // the device has nothing to do while it downloads the model
    const open = async () => {
      const start = performance.now();
      const describe = await openPictureModel(model, baseUrl);
      begin += performance.now() - start;
      return describe;
    };
    const result =
      "visit" in request
        ? await findPackages(request.visit, model, open)
        : await describePictures(request.pictures, model.side, await open());
    return { result, runTime: performance.now() - begin };
  },
);
