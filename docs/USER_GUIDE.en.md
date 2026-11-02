# User Guide — Raf Store

Raf Store («رفّ لإدارة المتاجر») is an offline program for grocery stores and supermarkets (Windows 10/11 and macOS). Your data stays on the store computer. There is no cloud, no sync between devices, and no automatic bank verification.

## 1. First run

1. Open the app and choose **Set up a new store**.
2. **Store:** enter the store name (and phone, optional).
3. **Owner account:** enter your name, a login name (Latin letters and digits) and a password of at least 8 characters.
4. **Recovery phrase:** 12 words appear, **once only**. Write them on paper now and keep the paper away from the store and the computer. Do not photograph them or save them on the device.
   - **Without this phrase, encrypted backups cannot be opened and the store cannot be restored. There is no other way.**
   - Anyone who has the phrase can read your data, so keep it like a safe key.
5. **Confirm phrase:** type the words the app asks for from your paper, then **Finish setup**.
6. **Staff:** go to **Staff and permissions**, choose **New staff member**, and give each person a name, a role (manager, cashier, stock clerk, report reader) and a PIN of 4 to 6 digits. Staff sign in by choosing their name and typing their PIN.

## 2. Daily routine

### Open a shift
1. In **Drawer and shifts** (or **Open shift** on the dashboard) enter the **opening cash in the drawer**.
2. Without an open shift, no sale can be made.

### Selling
1. Open **Point of sale**. Search by name or code, or scan the barcode (it adds the item). For weighed items enter the weight or the amount.
2. Check the cart, then choose the payment:
   - **Cash**.
   - **Bankak:** enter the transfer reference and the receiver. The transfer stays **pending** until an authorised person confirms it. It does not count as cash and does not reduce a debt before confirmation. Confirm it from the customer statement (**Confirm transfer**).
   - **On account:** a customer allowed credit must be selected.
   - **Mixed:** the payments must add up to the total.
3. Press **Complete sale**. If the sale goes over the customer's debt limit, the app asks for a manager's or the owner's PIN.
4. Shortcuts: F2 search, F4 customer, F8 hold, F9 pay. Held invoices are lost if the app is closed.

### Receipt and returns
- After saving, press **Print**. To print again press **Reprint**; the copy is marked «copy».
- **Return:** in **Invoices and returns** open the invoice, choose **Return from invoice**, set quantities and reason, then **Approve return**. No cash goes out for goods that were not paid for; an unpaid on-account invoice only has its debt reduced.

### Expenses and withdrawals
In **Drawer and shifts** record an **Expense** (electricity, transport…) or a **Withdrawal** from the drawer, with an amount and a required reason. Both reduce the expected cash.

### Close the shift
1. Count the drawer yourself and type it in **Counted cash**. The app never fills it for you.
2. The **difference** (shortage or overage) is shown. If there is one, write the **reason for difference** (required). A manager approves it in **Alerts**.
3. Press **Close shift**. A **backup is made automatically**, and its real result (succeeded or failed) is shown.

## 3. Customers and debts

- **New customer:** the name is required. Turn on credit, then set the **debt limit** and **due period** in days. The app never merges similar customers on its own, so check before creating one.
- **Statement:** open a customer to see every entry, the balance, overdue amounts and pending transfers. It can be printed.
- **Collecting an old debt:** from the customer statement choose **Record payment**. It is applied to the oldest due debt first (or manually by someone with permission). **A collection is not a sale and not profit.** Cash goes into the drawer; Bankak does not.
- **Customer credit (prepaid balance):** anything paid above the debt stays as the customer's credit. Use it in a new sale with **Use customer credit**, or apply it to a debt with **Apply customer credit to debt**.
- **Write off debt:** owner only, with a required reason. It appears in a separate report and is not a collection.

## 4. Stock and purchases

- **Products:** **New product** with name, price, opening quantity and cost. Add **units** (for example a carton = 12 packs) and several barcodes.
- **CSV import:** **Import CSV**, then **Preview**; errors and duplicates are shown and nothing changes. Then **Import valid rows**.
- **Purchases:** in **Purchases and suppliers** create a draft, add lines, then **Post invoice**. A draft does not change stock. A posted invoice cannot be edited; correct it with a purchase return.
- **Supplier payment:** from the supplier statement, in cash (comes out of the drawer) or by transfer. It cannot exceed what is owed.
- **Stock counts:** in **Stock counts and adjustments** choose **Start a count of all products** (or one category), enter what you actually counted, then **Post count**. Differences become adjustments with reasons (damaged, expired, lost, count difference). Selling is locked on counted items during the session.
- **Bulk repricing:** pick all products or one category, a percentage or fixed amount (negative to lower), and rounding; then **Preview** (before and after) and **Apply repricing**. To undo: in the operations list press **Reverse operation**, and every price returns to what it was before. It works on selling prices, not purchase prices.

## 5. Backups

In **Backup**:

1. Plug in the USB drive and choose **USB drive** under **Destination**. The app recognises the drive by its **ID**, not by its letter or name, so it will not write to a different drive that looks the same.
2. Choose **Use as backup destination after shift close**.
3. Press **Create backup now** at any time. The backup is encrypted and verified.
- **If the drive is unplugged** or cannot be written to: the backup fails with a clear message and **previous backups are left untouched**. Plug it back in and retry.
- **Retention:** by default 7 daily, 4 weekly and 3 monthly copies; older ones are removed after each successful backup, and the last good copy is never deleted. Change the numbers in **Backup retention policy**.
- **Restore (owner only):** **Restore store data** → choose the file → type the recovery phrase → review what will happen → type the store name to confirm. The app saves a **safety copy** of your current data first. When it finishes, close the app and open it again.
- **Manager mode:** on another computer choose **Open a read-only copy** on the start screen. It opens the backup **read-only** (reports), as of the backup date. It does not touch live data and cannot record sales or payments.

## 6. Alerts and sounds

Open **Alerts**. There are four levels:

| Level | Meaning |
|---|---|
| **Blocking** | Stops important work (such as a full disk) |
| **Needs approval** | A manager or the owner must approve it here (shift difference). A debt-limit override is approved by PIN at the sale and only recorded here |
| **Follow-up** | Needs attention (low stock, overdue debt, late backup, failed backup) |
| **Info** | For your information (backup completed) |

- **Read is not resolved.** Marking an alert as read does not resolve it; it clears when its cause goes away or when it is approved.
- Each level has one sound. If several alerts arrive together, one sound plays, and an ongoing alert does not repeat its sound.
- Only a manager changes sounds and volumes, in **Sounds**. The critical sound cannot be muted.
- **Important:** checks and alerts run **only while the app is open**. When it is closed nothing is checked; missed items are checked when you open it.

## 7. Reports

Open **Reports** (you see only the reports you have permission for: sales, collections, gross profit, expenses, stock, purchases, suppliers, debt aging, audit and backup logs), choose a report, set the period (default last 30 days) and press **View**. Then **Print** or **Export CSV** (opens in spreadsheet programs).

- **The profit shown is gross profit** (revenue − cost of goods). **It is not net profit**: it does not subtract expenses.
- Old-debt collections are kept apart from sales, and a pending Bankak transfer is not a collection.

## 8. Settings

- **Language and appearance:** Arabic or English; light, dark or follow system. Saved per user.
- **Store identity:** name, phone, address, **welcome message**, **logo**, a colour or image for the identity area, and the **printed receipt language**. The signature «Powered by Sting Systems» is fixed and cannot be removed.
- **License:** the owner installs the license file (.raflicense) sent by Sting Systems. **Selling and every store function work always**, with or without a license.
- **Updates:** 1) Back up to the USB drive. 2) Close the app and run the new version's installer **over the old one**; store data is in a separate folder and is not touched. 3) Open the app: it takes a **safety copy** automatically before upgrading the data. 4) If the upgrade fails, the data returns as it was.

## 9. If something goes wrong

- **Printer not printing:** the sale is **still saved**. Then press **Reprint**.
- **Disk almost full:** a red blocking banner appears. Free some space before continuing to sell.
- **Forgot a PIN:** the owner resets it in **Staff and permissions** → **Reset**.
- **Printer setup** is in **System and printer** (printer and paper size 58 or 80 mm).
- **Help:** contact **Sting Systems** with the version number (shown in **Updates**).

---

Raf Store — Powered by Sting Systems
