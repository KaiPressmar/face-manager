import { personAccessibleName } from "../../utils/personNameCore";
import { usePersonName } from "../../utils/personNames";

interface Props {
  /** Unique full name, the identity key. */
  name: string;
  className?: string;
  /** Skips the tooltip, e.g. when a parent already carries the title. */
  noTitle?: boolean;
}

/** Accessible name and tooltip for an interactive element showing a person. */
export function usePersonControlProps(name: string | null | undefined) {
  const { label, fullName } = usePersonName(name);
  return {
    label,
    fullName,
    title: label !== fullName ? fullName : undefined,
    accessibleName: personAccessibleName(label, fullName),
  };
}

/**
 * Short display name with the full name as tooltip. Inside a button or link,
 * give that element `aria-label={accessibleName}` from `usePersonControlProps`;
 * the text here is never duplicated in hidden markup.
 */
export default function PersonName({ name, className, noTitle }: Props) {
  const { label, fullName } = usePersonName(name);
  return (
    <span className={className} title={!noTitle && label !== fullName ? fullName : undefined}>
      {label}
    </span>
  );
}
