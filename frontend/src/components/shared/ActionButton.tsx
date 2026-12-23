import { forwardRef, type ButtonHTMLAttributes } from "react";
import { Icon, type IconName } from "./Icon";
import "./ActionButton.css";

type Props = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "quiet" | "danger";
  icon?: IconName;
  children: string;
};

/** Use a verb for children. A form submission must opt in with type="submit". */
export const ActionButton = forwardRef<HTMLButtonElement, Props>(function ActionButton(
  { variant = "secondary", icon, children, className = "", type = "button", ...attributes },
  ref,
) {
  const base =
    variant === "primary" || variant === "danger" ? "primary-button" : "secondary-button";
  return (
    <button
      ref={ref}
      type={type}
      className={`${base} action-button action-button--${variant} ${className}`}
      {...attributes}
    >
      {icon && <Icon name={icon} size={16} />}
      {children}
    </button>
  );
});
