import { FaceModelSetup } from "../setup/ModelPackageControls";
import { useModelPackage } from "../setup/useModelPackage";

export default function FaceModelSettings() {
  const model = useModelPackage("face");
  return (
    <section className="settings-card" aria-labelledby="settings-face-model">
      <h4 id="settings-face-model" className="settings-card__title">
        Gesichtserkennung
      </h4>
      <FaceModelSetup model={model} allowReplacement />
    </section>
  );
}
