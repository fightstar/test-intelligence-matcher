import { expect, type Page } from "@playwright/test";

// Fictional Page Object of a greenhouse planner.
export class PlannerPage {
  constructor(private readonly page: Page) {}

  get bedList() {
    return this.page.getByRole("list", { name: "Beds" });
  }

  async open(): Promise<void> {
    await this.page.goto("/planner");
    await expect(this.page.getByRole("heading", { name: "Planner" })).toBeVisible();
  }

  async addBed(name: string): Promise<void> {
    await this.page.getByRole("button", { name: "Add bed" }).click();
    await this.page.getByLabel("Bed name").fill(name);
    await this.page.getByRole("button", { name: "Save" }).click();
  }

  async expectBed(name: string): Promise<void> {
    await expect(this.bedList.getByText(name)).toBeVisible();
  }

  async archiveBed(name: string): Promise<void> {
    await this.bedList.getByText(name).click();
    await this.page.getByRole("button", { name: "Archive" }).click();
  }

  async expectWateringDisabled(): Promise<void> {
    await expect(this.page.getByRole("button", { name: "Water now" })).toBeDisabled();
  }
}
